import unittest
from unittest.mock import patch
from fastapi import FastAPI
from fastapi.testclient import TestClient

import weather_service as weather


FORECAST_DATA = {'timezone': 'Asia/Kolkata', 'current': {'time': '2026-11-21T01:15', 'temperature_2m': 23.5, 'apparent_temperature': 23.7, 'relative_humidity_2m': 74, 'weather_code': 2, 'wind_speed_10m': 5.8, 'precipitation': 0},
                 'daily': {'time': ['2026-11-21', '2026-11-22'], 'weather_code': [2, 61], 'temperature_2m_max': [30.3, 29.4], 'temperature_2m_min': [21.1, 20.5], 'precipitation_probability_max': [5, 85], 'precipitation_sum': [0, 2.5]}}


class WeatherTests(unittest.TestCase):
    def test_city_lookup_preserves_decimal_measurement_and_forecast(self):
        city = {'results': [{'name': 'Mumbai', 'admin1': 'Maharashtra', 'country': 'India', 'latitude': 19.07, 'longitude': 72.88}]}
        with patch.object(weather, 'fetch_json', side_effect=[city, FORECAST_DATA]) as get:
            result = weather.weather_lookup(weather.WeatherRequest(city='Mumbai'))
        self.assertEqual(result['location'], 'Mumbai, Maharashtra, India')
        self.assertEqual(result['current']['temperature'], 23.5)
        self.assertEqual(result['current']['condition'], 'partly cloudy')
        self.assertEqual(result['daily'][1]['rainChance'], 85)
        self.assertEqual(result['daily'][1]['condition'], 'light rain')
        self.assertEqual(get.call_args_list[1].args[1]['forecast_days'], 7)
        self.assertEqual(get.call_args_list[1].args[1]['timezone'], 'auto')

    def test_device_location_only_sends_rounded_coordinates(self):
        with patch.object(weather, 'fetch_json', return_value=FORECAST_DATA) as get:
            result = weather.weather_lookup(weather.WeatherRequest(latitude=19.123456, longitude=72.987654, accuracy=100))
        self.assertEqual(get.call_count, 1)
        self.assertEqual(get.call_args.args[1]['latitude'], 19.123)
        self.assertEqual(get.call_args.args[1]['longitude'], 72.988)
        self.assertEqual(result['locationType'], 'device')
        self.assertNotIn('latitude', result)
        self.assertNotIn('longitude', result)

    def test_weather_endpoint_validates_local_request_and_location(self):
        app = FastAPI()
        app.include_router(weather.router)
        client = TestClient(app, client=('127.0.0.1', 12345))
        with patch.object(weather, 'fetch_json') as get:
            self.assertEqual(client.post('/api/weather', json={'city':'Mumbai'}, headers={'Origin':'https://example.com'}).status_code, 403)
            self.assertEqual(client.post('/api/weather', json={'latitude':99,'longitude':20}, headers={'Origin':'http://localhost:5173'}).status_code, 422)
            self.assertEqual(client.post('/api/weather', json={'city':'Mumbai','latitude':19,'longitude':72}, headers={'Origin':'http://localhost:5173'}).status_code, 422)
            get.assert_not_called()
            get.return_value = {'results': []}
            self.assertEqual(client.post('/api/weather', json={'city':'Unknown City'}, headers={'Origin':'http://localhost:5173'}).status_code, 404)
