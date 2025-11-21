# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_all, collect_submodules
import sys
import os

datas = []
binaries = []

# ✅ Include i file del progetto
datas += [
    ('utils.py', '.'),
    ('callback_handlers.py', '.'),
    ('service_monitor_singleton.py', '.'),
]

# ✅ HIDDENIMPORTS COMPLETI
hiddenimports = [
    # Moduli del progetto
    'utils',
    'callback_handlers',
    'service_monitor_singleton',
    
    # SSL e Crypto
    '_ssl',
    '_hashlib',
    'ssl',
    'cryptography',
    'cryptography.fernet',  # ← AGGIUNGI
    'cryptography.hazmat.backends',
    'cryptography.hazmat.backends.openssl',
    'cryptography.hazmat.backends.openssl.backend',
    'cryptography.hazmat.primitives',
    'cryptography.hazmat.primitives.ciphers',
    'cryptography.hazmat.primitives.hashes',
    'cryptography.hazmat.primitives.kdf',  # ← AGGIUNGI
    'cryptography.hazmat.primitives.kdf.pbkdf2',  # ← AGGIUNGI
    'cryptography.x509',
    
    # Telegram e HTTPX
    'telegram',
    'telegram.ext',
    'telegram.error',
    'telegram.request',
    'telegram.request._httpxrequest',
    'telegram._update',
    'telegram._bot',
    'telegram._callbackquery',
    'telegram._message',
    'telegram._user',
    'httpx',
    'httpx._client',
    'httpx._config',
    'httpx._models',
    'httpcore',
    'httpcore.backends.sync',
    'httpcore.backends.asyncio',
    'h11',
    'h2',
    'hpack',
    'hyperframe',
    'certifi',
    'sniffio',
    'anyio',
    'anyio._backends._asyncio',
    'anyio._core._eventloop',
    
    # Aiohttp
    'aiohttp',
    'aiohttp.connector',
    'aiohttp.client',
    'aiohttp.helpers',
    'aiohttp.web',
    'aiohttp.streams',
    'multidict',
    'multidict._multidict',
    'yarl',
    'yarl._quoting_c',
    'async_timeout',
    'charset_normalizer',
    'charset_normalizer.md',
    'aiosignal',
    'frozenlist',
    'frozenlist._frozenlist',
    'attrs',
    'attrs.validators',
    
    # BeautifulSoup
    'bs4',
    'bs4.builder',
    'bs4.builder._lxml',
    'bs4.builder._htmlparser',
    'lxml',
    'lxml.etree',
    'lxml._elementpath',
    'html.parser',
    
    # Database
    'sqlite3',
    '_sqlite3',
    
    # Altre dipendenze
    'tinytuya',
    'tinytuya.core',
    'asyncio',
    'asyncio.subprocess',
    'psutil',
    'psutil._pswindows',
    'pickle',
    'pathlib',
    'logging.handlers',
    'signal',
    'socket',
    'hashlib',
    'json',
    're',
    'datetime',
    'time',
    'threading',
    'queue',
    'email',
    'email.message',
    'email.parser',
    'io',
    'sys',
    'warnings',
    'functools',
    'base64',  # ← AGGIUNGI
]

# Collect packages
for pkg in ['telegram', 'httpx', 'certifi', 'tinytuya', 'aiohttp', 'bs4', 'lxml', 'cryptography']:
    try:
        tmp_ret = collect_all(pkg)
        datas += tmp_ret[0]
        binaries += tmp_ret[1]
        hiddenimports += tmp_ret[2]
    except Exception as e:
        print(f"⚠️ Warning: Could not collect {pkg}: {e}")

# Collect submodules
for pkg in ['cryptography', 'httpcore', 'anyio']:
    try:
        hiddenimports += collect_submodules(pkg)
    except Exception as e:
        print(f"⚠️ Warning: Could not collect submodules for {pkg}: {e}")

block_cipher = None

excludes = [
    'tkinter',
    'matplotlib',
    'numpy',
    'pandas',
    'scipy',
    'PIL',
    'Pillow',
    'PyQt5',
    'PyQt6',
    'PySide2',
    'PySide6',
    'wx',
    'setuptools',
    'pkg_resources',
    'test',
    'unittest',
    'pydoc',
    'doctest',
    '_pytest',
    'pytest',
    'IPython',
    'notebook',
    'jupyter',
    'sphinx',
    'distutils',
]

a = Analysis(
    ['main.py'],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name='ServiceMonitor',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    runtime_tmpdir=None,
    console=True,
    disable_windowed_traceback=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=None,
)