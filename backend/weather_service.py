"""On-demand weather lookups for the local JARVIS frontend (no stored location data)."""
import math
from typing import Optional

import requests
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field, model_validator

from smart_actions import LOCAL_ORIGINS

router = APIRouter(prefix='/api/weather')
GEOCODER = 'https://geocoding-api.open-meteo.com/v1/search'
FORECAST = 'https://api.open-meteo.com/v1/forecast'
CURRENT_FIELDS = 'temperature_2m,apparent_temperature,relative_humidity_2m,weather_code,wind_speed_10m,precipitation'
DAILY_FIELDS = 'weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,precipitation_sum'


class WeatherRequest(BaseModel):
    city: Optional[str] = Field(default=None, max_length=100)
    latitude: Optional[float] = Field(default=None, ge=-90, le=90, allow_inf_nan=False)
    longitude: Optional[float] = Field(default=None, ge=-180, le=180, allow_inf_nan=False)
    accuracy: Optional[float] = Field(default=None, ge=0, le=20000000, allow_inf_nan=False)

    @model_validator(mode='after')
    def validate_location(self):
        if self.city is not None:
            self.city = self.city.strip()
            if len(self.city) < 2 or not all(c.isalnum() or c in " .,'’()-" for c in self.city):
                raise ValueError('Enter a valid city name')
            if self.latitude is not None or self.longitude is not None:
                raise ValueError('Choose either a city or device location')
        elif self.latitude is None or self.longitude is None:
            raise ValueError('A city or permitted device location is required')
        return self


def condition(code):
    labels = {
        0: 'clear skies', 1: 'mainly clear skies', 2: 'partly cloudy', 3: 'overcast',
        45: 'fog', 48: 'freezing fog', 51: 'light drizzle', 53: 'moderate drizzle', 55: 'heavy drizzle',
        56: 'light freezing drizzle', 57: 'heavy freezing drizzle', 61: 'light rain', 63: 'moderate rain',
        65: 'heavy rain', 66: 'light freezing rain', 67: 'heavy freezing rain', 71: 'light snow',
        73: 'moderate snow', 75: 'heavy snow', 77: 'snow grains', 80: 'light rain showers',
        81: 'moderate rain showers', 82: 'heavy rain showers', 85: 'light snow showers',
        86: 'heavy snow showers', 95: 'thunderstorms', 96: 'thunderstorms with small hail', 99: 'thunderstorms with heavy hail',
    }
    return labels.get(code, 'conditions unavailable')


def number(value):
    return round(value, 1) if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) else None


def fetch_json(url, params):
    response = requests.get(url, params=params, timeout=(5, 12))
    response.raise_for_status()
    data = response.json()
    if not isinstance(data, dict) or data.get('error'):
        raise ValueError('Weather data unavailable')
    return data


def find_city(city):
    names = [city]
    # Spoken city + state/country often arrives without a comma. Try a qualified search
    # only if the exact supplied text did not resolve.
    if ',' not in city:
        words = city.split()
        for suffix_length in range(1, min(3, len(words) - 1) + 1):
            names.append(' '.join(words[:-suffix_length]) + ', ' + ' '.join(words[-suffix_length:]))
    for name in names:
        result = fetch_json(GEOCODER, {'name': name, 'count': 5, 'language': 'en', 'format': 'json'})
        candidates = result.get('results') or []
        for place in candidates:
            if number(place.get('latitude')) is not None and number(place.get('longitude')) is not None:
                label = ', '.join(dict.fromkeys(str(place.get(key)) for key in ('name', 'admin1', 'country') if place.get(key)))
                return place['latitude'], place['longitude'], label or city
    return None


def weather_lookup(payload):
    if payload.city:
        match = find_city(payload.city)
        if match is None:
            raise HTTPException(404, 'City not found. Try the city with its state or country.')
        latitude, longitude, location = match
        location_type = 'city'
    else:
        # Forecasts use a weather grid, not a street address. Send only the precision
        # useful for the forecast and do not persist location or reverse-geocode it.
        latitude, longitude = round(payload.latitude, 3), round(payload.longitude, 3)
        location, location_type = 'your current location', 'device'

    data = fetch_json(FORECAST, {'latitude': latitude, 'longitude': longitude, 'current': CURRENT_FIELDS,
                                  'daily': DAILY_FIELDS, 'timezone': 'auto', 'forecast_days': 7,
                                  'temperature_unit': 'celsius', 'wind_speed_unit': 'kmh', 'precipitation_unit': 'mm'})
    current = data.get('current') or {}
    if number(current.get('temperature_2m')) is None or not current.get('time'):
        raise HTTPException(502, 'Current conditions are unavailable from the weather provider')
    daily = data.get('daily') or {}
    def field(key, index):
        values = daily.get(key) or []
        return values[index] if index < len(values) else None
    forecasts = []
    for index, date in enumerate((daily.get('time') or [])[:7]):
        forecasts.append({'date': date, 'condition': condition(field('weather_code', index)),
                          'high': number(field('temperature_2m_max', index)), 'low': number(field('temperature_2m_min', index)),
                          'rainChance': number(field('precipitation_probability_max', index)),
                          'precipitation': number(field('precipitation_sum', index))})
    return {'location': location, 'locationType': location_type, 'accuracy': number(payload.accuracy) if location_type == 'device' else None,
            'timezone': data.get('timezone'), 'source': 'Open-Meteo',
            'current': {'time': current['time'], 'temperature': number(current['temperature_2m']),
                        'feelsLike': number(current.get('apparent_temperature')), 'humidity': number(current.get('relative_humidity_2m')),
                        'condition': condition(current.get('weather_code')), 'wind': number(current.get('wind_speed_10m')),
                        'precipitation': number(current.get('precipitation'))}, 'daily': forecasts}


@router.post('')
def get_weather(payload: WeatherRequest, request: Request):
    if not request.client or request.client.host not in {'127.0.0.1', '::1'} or request.headers.get('origin') not in LOCAL_ORIGINS:
        raise HTTPException(403, 'Local JARVIS requests only')
    try:
        return weather_lookup(payload)
    except HTTPException:
        raise
    except (requests.RequestException, ValueError, TypeError, KeyError):
        raise HTTPException(502, 'Live weather service is unavailable. Please try again later.')
