import os
import re
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field


router = APIRouter()
LOCAL_ORIGINS = {
    'http://localhost:5173', 'http://localhost:5174',
    'http://127.0.0.1:5173', 'http://127.0.0.1:5174',
}


class ActionRequest(BaseModel):
    action: Literal['open_app', 'open_website']
    target: str = Field(min_length=1, max_length=2048)


def validate_website(value: str) -> str:
    if any(character.isspace() or ord(character) < 32 for character in value) or '\\' in value:
        raise ValueError('Invalid website address')
    parsed = urlsplit(value)
    hostname = parsed.hostname or ''
    if parsed.scheme not in ('http', 'https') or parsed.username or parsed.password or parsed.port is not None:
        raise ValueError('Only public HTTP and HTTPS websites are supported')
    labels = hostname.split('.')
    if (len(labels) < 2 or not re.fullmatch(r'[a-z][a-z0-9-]{1,62}', labels[-1])
            or labels[-1] in {'local', 'localhost', 'internal', 'lan', 'test', 'invalid'}
            or any(not re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?', label) for label in labels)):
        raise ValueError('A public website domain is required')
    return value


def launch_app(name: str):
    windows = Path(os.environ.get('WINDIR', r'C:\Windows'))
    system = windows / 'System32'
    program_files = Path(os.environ.get('ProgramFiles', r'C:\Program Files'))
    program_files_x86 = Path(os.environ.get('ProgramFiles(x86)', r'C:\Program Files (x86)'))
    local = Path(os.environ.get('LOCALAPPDATA', str(Path.home() / 'AppData' / 'Local')))
    apps = {
        'calculator': [system / 'calc.exe'],
        'notepad': [system / 'notepad.exe'],
        'paint': [system / 'mspaint.exe'],
        'file explorer': [windows / 'explorer.exe'],
        'task manager': [system / 'Taskmgr.exe'],
        'chrome': [program_files / 'Google/Chrome/Application/chrome.exe', program_files_x86 / 'Google/Chrome/Application/chrome.exe', local / 'Google/Chrome/Application/chrome.exe'],
        'edge': [program_files_x86 / 'Microsoft/Edge/Application/msedge.exe', program_files / 'Microsoft/Edge/Application/msedge.exe'],
        'brave': [program_files / 'BraveSoftware/Brave-Browser/Application/brave.exe', program_files_x86 / 'BraveSoftware/Brave-Browser/Application/brave.exe', local / 'BraveSoftware/Brave-Browser/Application/brave.exe'],
        'visual studio code': [local / 'Programs/Microsoft VS Code/Code.exe', program_files / 'Microsoft VS Code/Code.exe'],
    }
    if name == 'settings':
        os.startfile('ms-settings:')
        return
    if name not in apps:
        raise ValueError('That app is not in the supported app list')
    for path in apps[name]:
        if path.is_file():
            os.startfile(str(path))
            return
    raise FileNotFoundError('The requested app could not be found on this computer')


@router.post('/api/action')
def run_action(command: ActionRequest, request: Request):
    # These actions are intended only for the local JARVIS frontend.
    if (not request.client or request.client.host not in {'127.0.0.1', '::1'}
            or request.headers.get('origin') not in LOCAL_ORIGINS):
        raise HTTPException(status_code=403, detail='Local JARVIS requests only')
    try:
        if command.action == 'open_app':
            launch_app(command.target)
        else:
            os.startfile(validate_website(command.target))
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    except FileNotFoundError as error:
        raise HTTPException(status_code=404, detail='The requested app was not found') from error
    except (OSError, AttributeError) as error:
        raise HTTPException(status_code=503, detail='Windows could not open the requested target') from error
    return {'status': 'opened'}
