import arabic_reshaper
import concurrent.futures
import hashlib
import json
import logging
import os
import random
import re
import requests
import ssl
import sys
import threading
import time
import traceback
import urllib.parse
import urllib.request
import urllib3
import webbrowser
from bidi.algorithm import get_display
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from requests.adapters import HTTPAdapter

# ==================== 1. ENVIRONNEMENT, JOURNAUX & PONTS MATÉRIELS ANDROID ==============================

DEBUG = False
if DEBUG:
    os.environ['KIVY_LOG_LEVEL'] = 'info'
    os.environ['KIVY_NO_CONSOLELOG'] = '0'
else:
    os.environ['KIVY_LOG_LEVEL'] = 'error'
    os.environ['KIVY_NO_CONSOLELOG'] = '1'

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

from kivy.animation import Animation
from kivy.clock import Clock, mainthread
from kivy.config import Config
from kivy.core.clipboard import Clipboard
from kivy.core.text import LabelBase
from kivy.core.window import Window
from kivy.lang import Builder
from kivy.metrics import dp
from kivy.network.urlrequest import UrlRequest as OriginalUrlRequest
from kivy.properties import (
    BooleanProperty,
    ColorProperty,
    ListProperty,
    NumericProperty,
    ObjectProperty,
    StringProperty,
)
from kivy.storage.jsonstore import JsonStore
from kivy.uix.behaviors import ButtonBehavior
from kivy.uix.recycleview import RecycleView
from kivy.uix.recycleview.views import RecycleDataViewBehavior
from kivy.uix.widget import Widget
from kivy.utils import platform
from kivymd import fonts_path
from kivymd.app import MDApp
from kivymd.uix.boxlayout import MDBoxLayout
from kivymd.uix.button import MDIconButton
from kivymd.uix.card import MDCard, MDSeparator
from kivymd.uix.dialog import MDDialog
from kivymd.uix.fitimage import FitImage
from kivymd.uix.floatlayout import MDFloatLayout
from kivymd.uix.gridlayout import MDGridLayout
from kivymd.uix.label import MDIcon, MDLabel
from kivymd.uix.list import MDList
from kivymd.uix.pickers import MDDatePicker
from kivymd.uix.screen import MDScreen
from kivymd.uix.screenmanager import MDScreenManager
from kivymd.uix.scrollview import MDScrollView
from kivymd.uix.selectioncontrol import MDCheckbox
from kivymd.uix.textfield import MDTextField

if DEBUG:
    Config.set('kivy', 'log_level', 'info')
    Config.set('kivy', 'log_enable', 1)
else:
    Config.set('kivy', 'log_level', 'error')
    Config.set('kivy', 'log_enable', 0)
Config.set('graphics', 'max_fps', '60')
Config.set('graphics', 'multisamples', '0')
Config.write()

PythonActivity = None
ToneGenerator = None

if platform == 'android':
    try:
        from jnius import autoclass
        from android.permissions import Permission, request_permissions

        PythonActivity = autoclass('org.kivy.android.PythonActivity')
        ToneGenerator = autoclass('android.media.ToneGenerator')
    except Exception as exc:
        if DEBUG:
            print(f'[ANDROID INIT] Optional JNI bridge error: {exc}')

APP_DIR = os.path.dirname(os.path.abspath(__file__))
FONT_FILE = os.path.join(APP_DIR, 'font.ttf')
_custom_font_loaded = False
try:
    if os.path.exists(FONT_FILE) and os.path.isfile(FONT_FILE):
        for _fname in ('ArabicFont', 'Roboto', 'RobotoMedium', 'RobotoBold'):
            LabelBase.register(name=_fname, fn_regular=FONT_FILE, fn_bold=FONT_FILE)
        _custom_font_loaded = True
except Exception:
    _custom_font_loaded = False

if not _custom_font_loaded:
    _fb_reg = os.path.join(fonts_path, 'Roboto-Regular.ttf')
    _fb_bold = os.path.join(fonts_path, 'Roboto-Bold.ttf')
    try:
        LabelBase.register(name='ArabicFont', fn_regular=_fb_reg, fn_bold=_fb_bold)
    except Exception:
        LabelBase.register(name='ArabicFont', fn_regular=None, fn_bold=None)

_DEFAULT_RESHAPER = arabic_reshaper.ArabicReshaper(
    configuration={
        'delete_harakat': True,
        'support_ligatures': True,
        'use_unshaped_instead_of_isolated': True,
    }
)
_INPUT_RESHAPER = arabic_reshaper.ArabicReshaper(
    configuration={
        'delete_harakat': True,
        'support_ligatures': False,
        'use_unshaped_instead_of_isolated': True,
    }
)
_AR_ANTI_LIGATURE = '\u200c'
_AR_LAM_ALEF_RE = re.compile('([لﻝﻞﻟﻠ])([آأإاٱﭐﭑﺁﺂﺃﺄﺇﺈﺍﺎ])')
_AR_RAW_RE = re.compile('[\u0600-\u06ff\u0750-\u077f\u08a0-\u08ff]')


def ar_visual(text, shaper=None) -> str:
    if text is None:
        return ''
    if not isinstance(text, str):
        text = str(text)
    if not text or not _AR_RAW_RE.search(text):
        return text
    try:
        visual = get_display((shaper or _DEFAULT_RESHAPER).reshape(text))
        return _AR_LAM_ALEF_RE.sub(lambda m: m.group(1) + _AR_ANTI_LIGATURE + m.group(2), visual)
    except Exception:
        return text


# =============== 2. PROTOCOLE SERVEUR & CONSTANTES MÉTIER =====================

APP_NAME = 'MagPro Restaurant'
APP_VERSION = '8.1.0'
COPYRIGHT_YEAR = '2027'
API_PORT = 5000

PRODUCTS_PAGE_SIZE = 200
TABLES_REFRESH_INTERVAL = 5
HEARTBEAT_INTERVAL = 5
ADMIN_REFRESH_INTERVAL = 15

UNLIMITED_STOCK_VALUE = -999999999999
UNLIMITED_STOCK_THRESHOLD = -900000000000
MAX_AMOUNT_LIMIT = Decimal('1000000000')
MAX_QTY_LIMIT = Decimal('100000000')
MAX_PERCENT_LIMIT = Decimal('100')

DEFAULT_PRODUCT_ID = 1

DEFAULT_CUSTOMER_ALIASES = (
    'زبون افتراضي',
    'Comptoir',
    'Client',
    'DEFAULT_CUSTOMER',
    'COMPTOIR',
    'Passager',
)
DEFAULT_SUPPLIER_ALIASES = (
    'مورد افتراضي',
    'Fournisseur',
    'DEFAULT_SUPPLIER',
    'FOURNISSEUR',
)
DEFAULT_ENTITY_ALIASES = DEFAULT_CUSTOMER_ALIASES + DEFAULT_SUPPLIER_ALIASES
DEFAULT_PRODUCT_ALIASES = (
    'منتج افتراضي',
    'Default Product',
    'DEFAULT_PRODUCT_NAME',
    'Autre Article',
)

ROLE_ADMIN_ALIASES = ('مدير', 'مسؤول', 'Admin', 'Manager', 'Administrator')

FAM_ALL = 'TOUS'

DOC_BT = 'BT'
DOC_BV = 'BV'
DOC_BA = 'BA'
DOC_BI = 'BI'

DOC_LABELS_FR = {
    DOC_BT: 'Bon de Table',
    DOC_BV: 'Vente Rapide',
    DOC_BA: "Bon d'Achat",
    DOC_BI: 'Bon Initial',
}

DOC_VISUALS = {
    DOC_BT: {'name': 'Bon de Table', 'icon': 'silverware-fork-knife', 'color': (0.04, 0.56, 0.45, 1), 'bg': (0.93, 0.99, 0.97, 1)},
    DOC_BV: {'name': 'Vente Rapide', 'icon': 'lightning-bolt', 'color': (0.90, 0.42, 0.0, 1), 'bg': (1, 0.96, 0.91, 1)},
    DOC_BA: {'name': "Bon d'Achat", 'icon': 'truck', 'color': (0.85, 0.45, 0, 1), 'bg': (1, 0.98, 0.94, 1)},
    DOC_BI: {'name': 'Bon Initial', 'icon': 'database-plus', 'color': (0, 0.5, 0.5, 1), 'bg': (0.95, 0.99, 0.99, 1)},
}

EXPENSE_CATEGORIES = (
    'Autre',
    'Assurance',
    'Banque / Frais bancaires',
    'Comptabilité / Juridique',
    'Électricité / Gaz / Eau',
    'Emballage / Sachets',
    'Équipement / Matériel',
    'Fournitures',
    'Frais divers',
    'Impôts / Taxes',
    'Ingrédients / Cuisine',
    'Internet / Téléphone',
    'Livraison / Expédition',
    'Loyer',
    'Maintenance',
    'Nettoyage / Hygiène',
    'Publicité / Marketing',
    'Restauration / Café',
    'Salaires / Avances',
    'Sécurité / Gardiennage',
    'Transport / Carburant',
)

EXPENSE_CATEGORY_STYLES = {
    'Autre': {'icon': 'cash-minus', 'color': (0.80, 0.14, 0.14, 1), 'bg': (1, 0.93, 0.93, 1)},
    'Assurance': {'icon': 'shield-check-outline', 'color': (0.08, 0.45, 0.82, 1), 'bg': (0.90, 0.95, 1, 1)},
    'Banque / Frais bancaires': {'icon': 'bank-outline', 'color': (0.18, 0.35, 0.68, 1), 'bg': (0.91, 0.94, 1, 1)},
    'Comptabilité / Juridique': {'icon': 'scale-balance', 'color': (0.42, 0.25, 0.68, 1), 'bg': (0.95, 0.92, 1, 1)},
    'Électricité / Gaz / Eau': {'icon': 'lightning-bolt-outline', 'color': (0.88, 0.52, 0.0, 1), 'bg': (1, 0.96, 0.88, 1)},
    'Électricité/Gaz': {'icon': 'lightning-bolt-outline', 'color': (0.88, 0.52, 0.0, 1), 'bg': (1, 0.96, 0.88, 1)},
    'Emballage / Sachets': {'icon': 'package-variant', 'color': (0.62, 0.38, 0.12, 1), 'bg': (0.98, 0.94, 0.89, 1)},
    'Équipement / Matériel': {'icon': 'tools', 'color': (0.28, 0.38, 0.48, 1), 'bg': (0.92, 0.94, 0.97, 1)},
    'Fournitures': {'icon': 'package-variant-closed', 'color': (0.0, 0.55, 0.55, 1), 'bg': (0.90, 0.98, 0.98, 1)},
    'Frais divers': {'icon': 'dots-horizontal-circle-outline', 'color': (0.42, 0.46, 0.54, 1), 'bg': (0.94, 0.95, 0.97, 1)},
    'Impôts / Taxes': {'icon': 'receipt-text-outline', 'color': (0.76, 0.16, 0.26, 1), 'bg': (1, 0.92, 0.93, 1)},
    'Ingrédients / Cuisine': {'icon': 'food-apple-outline', 'color': (0.08, 0.58, 0.26, 1), 'bg': (0.91, 0.98, 0.93, 1)},
    'Internet / Téléphone': {'icon': 'wifi', 'color': (0.0, 0.48, 0.78, 1), 'bg': (0.90, 0.96, 1, 1)},
    'Livraison / Expédition': {'icon': 'truck-delivery', 'color': (0.85, 0.45, 0.0, 1), 'bg': (1, 0.95, 0.89, 1)},
    'Loyer': {'icon': 'home-city-outline', 'color': (0.35, 0.28, 0.78, 1), 'bg': (0.93, 0.92, 1, 1)},
    'Maintenance': {'icon': 'wrench-outline', 'color': (0.55, 0.32, 0.12, 1), 'bg': (0.98, 0.94, 0.90, 1)},
    'Nettoyage / Hygiène': {'icon': 'broom', 'color': (0.04, 0.58, 0.48, 1), 'bg': (0.90, 0.98, 0.96, 1)},
    'Publicité / Marketing': {'icon': 'bullhorn-outline', 'color': (0.68, 0.15, 0.58, 1), 'bg': (0.99, 0.92, 0.98, 1)},
    'Restauration / Café': {'icon': 'coffee-outline', 'color': (0.52, 0.30, 0.15, 1), 'bg': (0.97, 0.94, 0.91, 1)},
    'Salaires / Avances': {'icon': 'account-cash-outline', 'color': (0.04, 0.58, 0.25, 1), 'bg': (0.90, 0.98, 0.92, 1)},
    'Salaires/Avances': {'icon': 'account-cash-outline', 'color': (0.04, 0.58, 0.25, 1), 'bg': (0.90, 0.98, 0.92, 1)},
    'Sécurité / Gardiennage': {'icon': 'shield-lock-outline', 'color': (0.20, 0.30, 0.55, 1), 'bg': (0.91, 0.93, 0.98, 1)},
    'Transport / Carburant': {'icon': 'gas-station-outline', 'color': (0.08, 0.45, 0.82, 1), 'bg': (0.90, 0.95, 1, 1)},
}

TELEGRAM_BOT_TOKEN = 'GITHUB_SECRET_TELEGRAM_BOT_TOKEN'
TELEGRAM_ADMIN_ID = 'GITHUB_SECRET_TELEGRAM_ADMIN_ID'


def get_expense_style(category: str) -> dict:
    return EXPENSE_CATEGORY_STYLES.get(str(category or '').strip(), EXPENSE_CATEGORY_STYLES['Autre'])


class ServerProtocol:

    PRICE_CAT_DETAIL = 'تجزئة'

    @classmethod
    def is_admin_role(cls, role: str) -> bool:
        return str(role or '').strip() in ROLE_ADMIN_ALIASES

    @classmethod
    def is_default_entity_name(cls, name: str) -> bool:
        return str(name or '').strip() in DEFAULT_ENTITY_ALIASES

    @classmethod
    def is_default_product(cls, product: dict) -> bool:
        if not product:
            return False
        if str(product.get('id', '')) == str(DEFAULT_PRODUCT_ID):
            return True
        p_name = str(product.get('name', '')).strip()
        return p_name in DEFAULT_PRODUCT_ALIASES or p_name.lower().startswith('autre article')

    @classmethod
    def translate_server_error_fr(cls, raw_msg: str) -> str:
        msg = str(raw_msg or '').strip()
        if not msg:
            return 'Erreur inconnue renvoyée par le serveur.'
        low = msg.lower()
        if 'pin' in low and ('invalide' in low or 'denied' in low):
            return 'Accès refusé : Code PIN serveur invalide ou manquant.'
        if 'stock insufficient' in low:
            return msg.replace('Stock insufficient for', 'Stock insuffisant pour').replace(
                'Available:', 'Disponible :'
            ).replace('Required:', 'Demandé :')
        if 'product is used in transactions' in low:
            return 'Suppression impossible : ce produit est déjà utilisé dans des opérations.'
        if 'product name or code might exist' in low:
            return 'Erreur : ce nom de produit existe déjà.'
        if 'unq_entities_name_type' in low or 'violation of primary or unique key' in low or 'unique key' in low:
            return 'Erreur : ce nom existe déjà dans la liste.'
        if 'impossible de supprimer' in low or 'impossible de modifier' in low or 'hors limites' in low:
            return msg
        if 'mot de passe incorrect' in low:
            return "Nom d'utilisateur ou mot de passe incorrect."
        return msg


# ========================== 3. MOTEUR FINANCIER & VALIDATION =================================

class FinancialEngine:

    TWO_PLACES = Decimal('0.01')
    FOUR_PLACES = Decimal('0.0001')

    @staticmethod
    def to_decimal(value, default: str = '0.00') -> Decimal:
        if value is None or value == '':
            return Decimal(default)
        if isinstance(value, Decimal):
            return value if value.is_finite() else Decimal(default)
        try:
            d = Decimal(str(value).strip().replace(' ', '').replace(',', '.'))
            return d if d.is_finite() else Decimal(default)
        except (InvalidOperation, ValueError, TypeError):
            return Decimal(default)

    @classmethod
    def quantize_money(cls, value) -> Decimal:
        return cls.to_decimal(value).quantize(cls.TWO_PLACES, rounding=ROUND_HALF_UP)

    @classmethod
    def quantize_qty(cls, value) -> Decimal:
        return cls.to_decimal(value).quantize(cls.FOUR_PLACES, rounding=ROUND_HALF_UP)

    @classmethod
    def format_money(cls, value, with_currency: bool = True) -> str:
        val = cls.quantize_money(value)
        formatted = f'{val:,.2f}'.replace(',', ' ').replace('.', ',')
        return f'{formatted} DA' if with_currency else formatted

    @classmethod
    def format_qty(cls, value) -> str:
        d = cls.to_decimal(value)
        if d == d.to_integral_value():
            return str(int(d))
        return f'{d.normalize():f}'

    @classmethod
    def calculate_cart_totals(cls, cart_items: list) -> Decimal:
        total = Decimal('0.00')
        for item in cart_items or []:
            p = max(Decimal('0.00'), cls.to_decimal(item.get('price', 0)))
            q = max(Decimal('0.0000'), cls.to_decimal(item.get('qty', 0)))
            total += cls.quantize_money(p * q)
        return cls.quantize_money(total)

    @classmethod
    def validate_item_bounds(cls, qty, price=0) -> tuple:
        q = cls.to_decimal(qty)
        p = cls.to_decimal(price)
        if q <= Decimal('0') or q > MAX_QTY_LIMIT:
            return False, f'Quantité invalide : doit être comprise entre 0 et {int(MAX_QTY_LIMIT):,}.'
        if p < Decimal('0') or p >= MAX_AMOUNT_LIMIT:
            return False, 'Prix unitaire invalide ou hors limites autorisées.'
        return True, ''


def sanitize_note(note_text) -> str:
    if not note_text:
        return ''
    return str(note_text).replace('"', '').replace("'", '').strip()[:200]


def get_device_id_str() -> str:
    if platform == 'android' and PythonActivity is not None:
        try:
            from jnius import autoclass
            resolver = PythonActivity.mActivity.getContentResolver()
            secure = autoclass('android.provider.Settings$Secure')
            android_id = secure.getString(resolver, secure.ANDROID_ID)
            return str(android_id) if android_id else 'ANDROID_UNKNOWN'
        except Exception:
            return 'ANDROID_ERR_ID'
    if platform == 'win':
        return 'PC_DEBUG_ID_12345'
    return 'UNKNOWN_DEVICE_ID'


# ==================== 4. STOCKAGE LOCAL SÉCURISÉ & CACHE D'IMAGES================================

def load_safe_store(data_dir: str, filename: str) -> JsonStore:
    path = os.path.join(data_dir, filename)
    try:
        return JsonStore(path)
    except Exception:
        try:
            if os.path.exists(path):
                os.remove(path)
        except Exception:
            pass
        try:
            return JsonStore(path)
        except Exception:
            import tempfile
            return JsonStore(os.path.join(tempfile.gettempdir(), f'fallback_{filename}'))


class ImageCacheManager:
    def __init__(self, base_dir: str, cache_dir_name: str = 'image_cache'):
        self.cache_dir = os.path.join(base_dir, cache_dir_name)
        os.makedirs(self.cache_dir, exist_ok=True)
        self._mem_cache = {}
        self._mem_lock = threading.Lock()
        self._http_session = None

    def get_http_session(self) -> requests.Session:
        if self._http_session is None:
            sess = requests.Session()
            adapter = HTTPAdapter(pool_connections=8, pool_maxsize=8)
            sess.mount('http://', adapter)
            sess.mount('https://', adapter)
            self._http_session = sess
        return self._http_session

    def clear_memory_cache(self):
        with self._mem_lock:
            self._mem_cache.clear()

    @staticmethod
    def build_server_keys(local_ip: str, ext_ip: str, active_ip: str = '') -> tuple:
        clean_loc = str(local_ip or '').strip().rstrip('/').replace('http://', '').replace('https://', '')
        clean_ext = str(ext_ip or '').strip().rstrip('/').replace('http://', '').replace('https://', '')
        primary_key = f'{clean_loc}|{clean_ext}' if (clean_loc or clean_ext) else str(active_ip or 'default')
        candidates = [primary_key]
        for host in (active_ip, local_ip, ext_ip):
            base = ApiClient.build_base_url(host) if host else ''
            if base and base not in candidates:
                candidates.append(base)
        if clean_loc and f'{clean_loc}|' not in candidates:
            candidates.append(f'{clean_loc}|')
        if clean_ext and f'|{clean_ext}' not in candidates:
            candidates.append(f'|{clean_ext}')
        return primary_key, candidates

    def get_cache_path(self, server_key: str, product_id: str, url: str):
        try:
            real_filename = url.split('/')[-1].split('?')[0]
            ext = os.path.splitext(real_filename)[1] or '.jpg'
            srv_hash = hashlib.md5(server_key.encode()).hexdigest()[:6]
            url_hash = hashlib.md5(real_filename.encode()).hexdigest()[:8]
            return os.path.join(self.cache_dir, f'prod_{srv_hash}_{product_id}_{url_hash}{ext}')
        except Exception:
            return None

    def resolve_cached_path(self, candidate_keys: list, product_id: str, image_filename: str) -> str:
        fname = str(image_filename or '').strip()
        if not fname:
            return ''
        pid = str(product_id)
        primary_key = candidate_keys[0] if candidate_keys else 'default'
        mem_key = (primary_key, pid, fname)
        with self._mem_lock:
            cached = self._mem_cache.get(mem_key, '')
        if cached:
            if os.path.isfile(cached) and os.path.getsize(cached) > 0:
                return cached
            with self._mem_lock:
                self._mem_cache.pop(mem_key, None)

        safe_name = urllib.parse.quote(fname)
        name_variants = [safe_name] if safe_name == fname else [safe_name, fname]
        for srv_key in candidate_keys:
            for name_v in name_variants:
                path = self.get_cache_path(srv_key, pid, name_v)
                if path and os.path.isfile(path) and os.path.getsize(path) > 0:
                    with self._mem_lock:
                        self._mem_cache[mem_key] = path
                    return path
        return ''

    def register_cached_path(self, primary_key: str, product_id: str, image_filename: str, path: str):
        fname = str(image_filename or '').strip()
        if not fname or not path:
            return
        with self._mem_lock:
            self._mem_cache[(primary_key, str(product_id), fname)] = path

    def clean_old_versions(self, server_key: str, product_id: str, current_filename: str):
        try:
            srv_hash = hashlib.md5(server_key.encode()).hexdigest()[:6]
            prefix = f'prod_{srv_hash}_{product_id}_'
            for f in os.listdir(self.cache_dir):
                if f.startswith(prefix) and f != current_filename and not f.endswith('.tmp'):
                    try:
                        os.remove(os.path.join(self.cache_dir, f))
                    except Exception:
                        pass
        except Exception:
            pass

# ================= 5. CLIENT HTTP / API UNIFIÉ (PIN AUTOMATIQUE & CLASSIFICATION D'ERREURS)==============================


class CustomUrlRequest(OriginalUrlRequest):

    def __init__(self, url, **kwargs):
        app = MDApp.get_running_app()
        headers = dict(kwargs.get('req_headers') or {})
        headers.setdefault('Content-type', 'application/json')
        headers.setdefault('Accept', 'application/json')
        headers.setdefault('User-Agent', 'MagProRestoMobile/Android')
        if 'X-Server-PIN' not in headers and app and getattr(app, 'store', None) and app.store.exists('config'):
            pin = str(app.store.get('config').get('server_pin', '') or '').strip()
            if pin:
                headers['X-Server-PIN'] = pin
        kwargs['req_headers'] = headers
        kwargs['verify'] = False
        super().__init__(url, **kwargs)


UrlRequest = CustomUrlRequest


class ApiClient:

    @staticmethod
    def build_base_url(host: str) -> str:
        clean = str(host or '').strip().rstrip('/')
        if not clean:
            return ''
        if re.search('[a-zA-Z]', clean):
            no_proto = clean.replace('https://', '').replace('http://', '').strip('/')
            return f'https://{no_proto}'
        no_proto = clean.replace('http://', '').replace('https://', '').strip('/')
        if ':' in no_proto:
            return f'http://{no_proto}'
        return f'http://{no_proto}:{API_PORT}'

    @staticmethod
    def candidate_urls(local_ip: str, ext_ip: str, path: str) -> list:
        urls = []
        clean_ext = str(ext_ip or '').strip().rstrip('/').replace('https://', '').replace('http://', '')
        clean_loc = str(local_ip or '').strip().rstrip('/').replace('http://', '').replace('https://', '')
        p = path if path.startswith('/') else f'/{path}'
        if clean_ext:
            if re.search('[a-zA-Z]', clean_ext):
                urls.extend([f'https://{clean_ext}{p}', f'http://{clean_ext}{p}'])
            elif ':' in clean_ext:
                urls.append(f'http://{clean_ext}{p}')
            else:
                urls.extend([f'http://{clean_ext}:{API_PORT}{p}', f'http://{clean_ext}{p}'])
        if clean_loc:
            if ':' in clean_loc:
                urls.append(f'http://{clean_loc}{p}')
            else:
                urls.extend([f'http://{clean_loc}:{API_PORT}{p}', f'http://{clean_loc}{p}'])
        return urls

    @staticmethod
    def build_headers(pin: str = '', extra: dict = None) -> dict:
        headers = {
            'Content-type': 'application/json',
            'Accept': 'application/json',
            'User-Agent': 'MagProRestoMobile/Android',
        }
        if not pin:
            app = MDApp.get_running_app()
            if app and getattr(app, 'store', None) and app.store.exists('config'):
                pin = str(app.store.get('config').get('server_pin', '') or '').strip()
        if pin:
            headers['X-Server-PIN'] = str(pin).strip()
        if extra:
            headers.update(extra)
        return headers

    @staticmethod
    def extract_error_message(req, result) -> tuple:
        status_code = getattr(req, 'resp_status', None) if req else None
        raw_msg = ''
        if isinstance(result, dict):
            raw_msg = result.get('message') or result.get('error') or ''
        elif isinstance(result, bytes):
            try:
                parsed = json.loads(result.decode('utf-8', errors='ignore'))
                if isinstance(parsed, dict):
                    raw_msg = parsed.get('message') or parsed.get('error') or ''
            except Exception:
                raw_msg = result.decode('utf-8', errors='ignore')[:200]
        elif isinstance(result, str):
            try:
                parsed = json.loads(result)
                if isinstance(parsed, dict):
                    raw_msg = parsed.get('message') or parsed.get('error') or ''
            except Exception:
                raw_msg = result[:200]

        if status_code in (400, 401, 403, 404, 409, 422, 429, 500):
            if raw_msg:
                return True, ServerProtocol.translate_server_error_fr(raw_msg)
            if status_code == 403:
                return True, 'Accès refusé : Code PIN serveur invalide.'
            if status_code == 401:
                return True, 'Authentification requise ou refusée.'
            return True, f'Opération refusée par le serveur (Code {status_code}).'

        if isinstance(result, dict) and result.get('status') == 'error':
            return True, ServerProtocol.translate_server_error_fr(raw_msg)

        if status_code in (502, 503, 504) or status_code is None:
            return False, 'Serveur inaccessible ou délai dépassé.'

        return False, ServerProtocol.translate_server_error_fr(raw_msg)


# ================================= 6. LANGAGE KV & WIDGETS PERSONNALISÉS =========================================

KV_BUILDER = '''
<ProductGridItem>:
    orientation: 'vertical'
    size_hint_y: None
    height: dp(198)
    padding: dp(3)
    spacing: 0

    MDCard:
        orientation: 'vertical'
        radius: [14]
        elevation: 0
        line_color: (0.86, 0.89, 0.94, 1)
        line_width: 1
        md_bg_color: (0.91, 0.96, 1, 1) if root.state == 'down' else (1, 1, 1, 1)
        spacing: 0

        MDRelativeLayout:
            size_hint_y: 0.68

            FitImage:
                id: product_img
                source: root.image_source
                radius: [13, 13, 0, 0]
                mipmap: True
                opacity: (0.4 if root.is_exhausted else 1) if self.source else 0

            MDIcon:
                icon: "silverware-fork-knife"
                theme_text_color: "Custom"
                text_color: (0.72, 0.76, 0.82, 1)
                font_size: "46sp"
                pos_hint: {'center_x': .5, 'center_y': .5}
                opacity: (0.2 if root.is_exhausted else 0.85) if root.image_source == '' else 0

            MDCard:
                size_hint: None, None
                size: dp(64), dp(24)
                pos_hint: {'top': 0.95, 'x': 0.04}
                radius: [9]
                md_bg_color: (0.85, 0.14, 0.14, 0.95)
                elevation: 0
                opacity: 1 if (root.has_promo and not root.is_exhausted) else 0
                MDLabel:
                    text: "PROMO"
                    halign: 'center'
                    valign: 'center'
                    bold: True
                    theme_text_color: "Custom"
                    text_color: 1, 1, 1, 1
                    font_size: "10.5sp"

            MDCard:
                size_hint: None, None
                size: dp(96), dp(34)
                pos_hint: {'center_x': 0.5, 'center_y': 0.5}
                md_bg_color: (0.86, 0.16, 0.16, 0.95)
                radius: [14]
                elevation: 1
                opacity: 1 if root.is_exhausted else 0
                MDLabel:
                    text: "Épuisé"
                    halign: 'center'
                    valign: 'center'
                    bold: True
                    theme_text_color: "Custom"
                    text_color: 1, 1, 1, 1
                    font_size: "15sp"

            MDCard:
                size_hint: None, None
                size: dp(84), dp(27)
                pos_hint: {'top': 0.95, 'right': 0.96}
                radius: [9]
                md_bg_color: (1, 0.86, 0.08, 0.96) if not root.is_exhausted else (0.72, 0.74, 0.78, 0.95)
                elevation: 0
                MDLabel:
                    text: root.text_price
                    halign: 'center'
                    valign: 'center'
                    bold: True
                    font_size: "12.5sp"
                    theme_text_color: "Custom"
                    text_color: (0.1, 0.12, 0.16, 1)
                    font_name: 'ArabicFont'

        MDBoxLayout:
            orientation: 'vertical'
            size_hint_y: 0.32
            padding: [dp(6), dp(3), dp(6), dp(4)]
            MDLabel:
                text: root.text_name
                halign: 'center'
                valign: 'middle'
                bold: True
                font_size: "14sp"
                line_height: 0.96
                max_lines: 3
                shorten: False
                theme_text_color: "Hint" if root.is_exhausted else "Custom"
                text_color: (0.1, 0.12, 0.16, 1)
                font_name: 'ArabicFont'
                text_size: self.width, self.height

<ProductGridRV>:
    viewclass: 'ProductGridItem'
    RecycleGridLayout:
        id: products_grid
        cols: 2
        default_size: None, dp(198)
        default_size_hint: 1, None
        size_hint_y: None
        height: self.minimum_height
        spacing: dp(6)
        padding: [dp(8), dp(8), dp(8), dp(12)]

<ManageProductItem>:
    orientation: 'vertical'
    size_hint_y: None
    height: dp(104)
    padding: 0
    spacing: 0

    MDCard:
        orientation: 'horizontal'
        padding: [dp(10), dp(8)]
        spacing: dp(10)
        radius: [14]
        elevation: 0
        line_color: (0.93, 0.76, 0.76, 1) if root.is_exhausted else (0.89, 0.91, 0.94, 1)
        line_width: 1.1 if root.is_exhausted else 1
        md_bg_color: (1, 0.98, 0.98, 1) if root.is_exhausted else (1, 1, 1, 1)

        MDCard:
            size_hint: None, None
            size: dp(54), dp(54)
            radius: [12]
            elevation: 0
            md_bg_color: root.thumb_bg
            line_color: (0.88, 0.91, 0.95, 1)
            line_width: 1
            pos_hint: {'center_y': .5}
            ripple_behavior: True
            on_release: root.on_zoom()

            MDFloatLayout:
                MDIcon:
                    icon: root.icon_name
                    theme_text_color: "Custom"
                    text_color: root.icon_color
                    size_hint: None, None
                    size: dp(30), dp(30)
                    halign: "center"
                    valign: "middle"
                    pos_hint: {'center_x': .5, 'center_y': .5}
                    font_size: '26sp'
                    opacity: 0 if root.image_source else 1

                FitImage:
                    source: root.image_source if root.image_source else ''
                    radius: [11]
                    mipmap: True
                    opacity: 1 if root.image_source else 0
                    pos_hint: {'center_x': .5, 'center_y': .5}

        MDCard:
            orientation: 'vertical'
            size_hint_x: 1
            size_hint_y: 1
            elevation: 0
            md_bg_color: (0, 0, 0, 0)
            radius: [8]
            ripple_behavior: True
            padding: [dp(2), dp(2)]
            spacing: dp(4)
            on_release: root.on_tap()

            MDLabel:
                text: root.text_name
                font_style: "Subtitle1"
                bold: True
                size_hint_y: 1
                text_size: self.size
                valign: 'center'
                halign: 'left'
                max_lines: 2
                shorten: False
                font_size: '14.5sp'
                theme_text_color: "Custom"
                text_color: (0.1, 0.12, 0.16, 1)
                font_name: 'ArabicFont'

            MDBoxLayout:
                orientation: 'horizontal'
                size_hint_y: None
                height: dp(26)
                spacing: dp(6)

                MDLabel:
                    text: root.text_price
                    font_style: "Subtitle1"
                    theme_text_color: "Custom"
                    text_color: root.price_color
                    bold: True
                    size_hint_x: 0.56
                    size_hint_y: 1
                    text_size: self.size
                    valign: 'center'
                    halign: 'left'
                    max_lines: 1
                    font_size: '15sp'
                    font_name: 'ArabicFont'

                MDBoxLayout:
                    size_hint_x: 0.44
                    size_hint_y: None
                    height: dp(24)
                    padding: [dp(5), 0]
                    pos_hint: {'center_y': .5}
                    canvas.before:
                        Color:
                            rgba: root.stock_bg
                        RoundedRectangle:
                            pos: self.pos
                            size: self.size
                            radius: [dp(7)]

                    MDLabel:
                        text: root.text_stock
                        theme_text_color: "Custom"
                        text_color: root.stock_color
                        size_hint_y: 1
                        text_size: self.size
                        halign: 'center'
                        valign: 'center'
                        bold: True
                        max_lines: 1
                        shorten: True
                        shorten_from: 'right'
                        font_size: '11sp'
                        font_name: 'ArabicFont'

        MDCard:
            id: btn_toggle_status
            orientation: 'vertical'
            size_hint: None, None
            size: dp(82), dp(74)
            pos_hint: {'center_y': .5}
            radius: [12]
            elevation: 0
            md_bg_color: (1, 0.91, 0.91, 1) if root.is_exhausted else (0.89, 0.98, 0.91, 1)
            line_color: (0.86, 0.24, 0.24, 0.55) if root.is_exhausted else (0.10, 0.62, 0.28, 0.45)
            line_width: 1.1
            padding: [dp(4), dp(8)]
            spacing: dp(4)
            ripple_behavior: True
            on_release: root.on_toggle_status()

            Widget:
                size_hint_y: 1

            MDIcon:
                icon: 'close-circle-outline' if root.is_exhausted else 'check-circle-outline'
                theme_text_color: "Custom"
                text_color: (0.82, 0.12, 0.12, 1) if root.is_exhausted else (0.04, 0.58, 0.22, 1)
                font_size: "24sp"
                size_hint: None, None
                size: dp(26), dp(26)
                pos_hint: {'center_x': .5}

            MDLabel:
                text: "Épuisé" if root.is_exhausted else "Disponible"
                theme_text_color: "Custom"
                text_color: (0.82, 0.12, 0.12, 1) if root.is_exhausted else (0.04, 0.58, 0.22, 1)
                font_size: "11sp"
                bold: True
                halign: 'center'
                valign: 'center'
                size_hint_y: None
                height: dp(18)
                max_lines: 1

            Widget:
                size_hint_y: 1

<ManageProductRV>:
    viewclass: 'ManageProductItem'
    RecycleBoxLayout:
        default_size: None, dp(104)
        default_size_hint: 1, None
        size_hint_y: None
        height: self.minimum_height
        orientation: 'vertical'
        spacing: dp(8)
        padding: [dp(12), dp(10), dp(12), dp(12)]

<TableRecycleItem>:
    orientation: 'vertical'
    size_hint_y: None
    height: dp(148)
    padding: dp(3)

    MDBoxLayout:
        id: card_container
        orientation: 'vertical'
        radius: [14]
        md_bg_color: root.card_bg_color
        canvas.before:
            Color:
                rgba: (0, 0, 0, 0.10)
            RoundedRectangle:
                pos: (self.x, self.y - dp(2))
                size: self.size
                radius: [14]

        MDBoxLayout:
            id: header_box
            size_hint_y: None
            height: dp(42)
            padding: [dp(8), 0]
            md_bg_color: (0, 0, 0, 0.12)
            radius: [14, 14, 0, 0]

            MDLabel:
                id: lbl_name
                text: root.text_name
                halign: 'center'
                valign: 'middle'
                bold: True
                theme_text_color: 'Custom'
                text_color: root.text_color
                font_name: 'ArabicFont'
                font_size: '15.5sp'
                max_lines: 2
                shorten: True
                shorten_from: 'right'
                text_size: self.size

            MDIconButton:
                id: btn_megaphone
                icon: 'bullhorn'
                theme_text_color: 'Custom'
                text_color: (1, 0.85, 0, 1)
                pos_hint: {'center_y': 0.5}
                icon_size: '21sp'
                size_hint_x: None
                width: dp(38) if root.show_megaphone else 0
                opacity: 1 if root.show_megaphone else 0
                disabled: not root.show_megaphone
                on_release: root.on_megaphone_tap()

        MDBoxLayout:
            id: body_box
            orientation: 'vertical'
            padding: [dp(6), dp(4), dp(6), dp(6)]
            spacing: dp(2)

            MDBoxLayout:
                id: standard_body
                orientation: 'vertical'
                spacing: dp(2)
                opacity: 0 if root.is_split_chairs else 1
                size_hint_y: None if root.is_split_chairs else 1
                height: 0 if root.is_split_chairs else dp(88)

                Widget:
                    size_hint_y: 1

                MDIcon:
                    icon: root.icon_name
                    theme_text_color: 'Custom'
                    text_color: root.text_color
                    halign: 'center'
                    valign: 'middle'
                    font_size: '34sp'
                    size_hint: (None, None)
                    size: (dp(40), dp(40))
                    pos_hint: {'center_x': 0.5}

                MDLabel:
                    text: root.text_info
                    halign: 'center'
                    valign: 'middle'
                    bold: True
                    theme_text_color: 'Custom'
                    text_color: root.text_color
                    font_style: 'H6'
                    font_size: '16.5sp'
                    size_hint_y: None
                    height: dp(30)
                    text_size: self.size

                Widget:
                    size_hint_y: 1

            MDGridLayout:
                id: chairs_grid
                cols: 2
                spacing: dp(5)
                padding: dp(3)
                opacity: 1 if root.is_split_chairs else 0
                size_hint_y: 1 if root.is_split_chairs else None
                height: dp(88) if root.is_split_chairs else 0

<TableRecycleView>:
    viewclass: 'TableRecycleItem'
    RecycleGridLayout:
        id: tables_grid
        cols: 2
        default_size: None, dp(148)
        default_size_hint: 1, None
        size_hint_y: None
        height: self.minimum_height
        spacing: dp(10)
        padding: dp(12)

<HistoryRecycleItem>:
    orientation: "vertical"
    size_hint_y: None
    height: dp(122)
    padding: [dp(12), dp(10)]
    spacing: dp(6)
    radius: [14]
    elevation: 0
    line_color: (0.87, 0.89, 0.93, 1)
    line_width: 1
    ripple_behavior: True
    md_bg_color: root.bg_color
    on_release: root.on_tap()

    MDBoxLayout:
        orientation: "horizontal"
        size_hint_y: None
        height: dp(36)
        spacing: dp(10)

        MDFloatLayout:
            size_hint: None, None
            size: dp(36), dp(36)
            pos_hint: {"center_y": .5}
            canvas.before:
                Color:
                    rgba: (1, 1, 1, 0.92)
                RoundedRectangle:
                    pos: self.pos
                    size: self.size
                    radius: [dp(18)]

            MDIcon:
                icon: root.icon_name
                theme_text_color: "Custom"
                text_color: root.icon_color
                size_hint: None, None
                size: dp(22), dp(22)
                halign: "center"
                valign: "middle"
                pos_hint: {"center_x": .5, "center_y": .5}
                font_size: "20sp"

        MDBoxLayout:
            orientation: "vertical"
            spacing: dp(1)
            pos_hint: {"center_y": .5}

            MDLabel:
                text: root.text_type
                bold: True
                font_style: "Subtitle1"
                font_size: "15sp"
                theme_text_color: "Primary"
                font_name: 'ArabicFont'
                halign: "left"
                size_hint_y: None
                height: dp(20)
                shorten: True
                shorten_from: 'right'

            MDLabel:
                text: root.text_ref
                font_style: "Caption"
                font_size: "11.5sp"
                theme_text_color: "Secondary"
                font_name: 'ArabicFont'
                halign: "left"
                size_hint_y: None
                height: dp(15) if root.text_ref else 0
                opacity: 1 if root.text_ref else 0
                shorten: True
                shorten_from: 'right'

    MDLabel:
        text: root.text_entity
        font_style: "Subtitle1"
        font_size: "14.5sp"
        bold: True
        theme_text_color: "Custom"
        text_color: (0.1, 0.12, 0.16, 1)
        font_name: 'ArabicFont'
        size_hint_y: 1
        text_size: self.size
        valign: "center"
        halign: "left"
        max_lines: 2
        shorten: False

    MDBoxLayout:
        orientation: "horizontal"
        size_hint_y: None
        height: dp(22) if (root.text_date or root.text_amount) else 0
        opacity: 1 if (root.text_date or root.text_amount) else 0

        MDLabel:
            text: root.text_date
            font_style: "Caption"
            font_size: "11.5sp"
            theme_text_color: "Hint"
            halign: "left"
            valign: "center"
            size_hint_x: 0.45
            font_name: 'ArabicFont'

        MDLabel:
            text: root.text_amount
            font_style: "Subtitle1"
            bold: True
            theme_text_color: "Custom"
            text_color: root.icon_color
            halign: "right"
            valign: "center"
            font_size: "15.5sp"
            size_hint_x: 0.55
            font_name: 'ArabicFont'

<HistoryRecycleView>:
    viewclass: 'HistoryRecycleItem'
    RecycleBoxLayout:
        default_size: None, dp(122)
        default_size_hint: 1, None
        size_hint_y: None
        height: self.minimum_height
        orientation: 'vertical'
        spacing: dp(8)
        padding: [dp(2), dp(4)]

<MgmtEntityRecycleItem>:
    orientation: "horizontal"
    size_hint_y: None
    height: dp(88)
    padding: [dp(12), dp(8)]
    spacing: dp(10)
    ripple_behavior: True
    md_bg_color: root.bg_color
    line_color: (0.89, 0.91, 0.94, 1)
    line_width: 1
    radius: [12]
    elevation: 0
    on_release: root.on_pay()

    MDFloatLayout:
        size_hint: None, None
        size: dp(42), dp(42)
        pos_hint: {"center_y": .5}
        canvas.before:
            Color:
                rgba: (0.93, 0.95, 0.98, 1)
            RoundedRectangle:
                pos: self.pos
                size: self.size
                radius: [dp(21)]

        MDIcon:
            icon: "account-circle"
            theme_text_color: "Custom"
            text_color: (0.35, 0.42, 0.52, 1)
            size_hint: None, None
            size: dp(26), dp(26)
            halign: "center"
            valign: "middle"
            pos_hint: {"center_x": .5, "center_y": .5}
            font_size: "24sp"

    MDBoxLayout:
        orientation: "vertical"
        size_hint_x: 1
        size_hint_y: 1
        spacing: dp(2)

        MDLabel:
            text: root.text_name
            bold: True
            font_style: "Subtitle1"
            font_size: "15sp"
            font_name: 'ArabicFont'
            theme_text_color: "Custom"
            text_color: (0.1, 0.12, 0.16, 1)
            size_hint_y: 1
            text_size: self.size
            valign: "center"
            halign: "left"
            max_lines: 2
            shorten: False

        MDLabel:
            text: root.text_balance
            font_style: "Caption"
            font_name: 'ArabicFont'
            markup: True
            theme_text_color: "Secondary"
            halign: "left"
            size_hint_y: None
            height: dp(18)

    MDCard:
        id: btn_hist
        size_hint: None, None
        size: dp(38), dp(38)
        radius: [19]
        elevation: 0
        md_bg_color: (0.88, 0.96, 0.96, 1)
        ripple_behavior: True
        pos_hint: {"center_y": .5}
        on_release: root.on_history()

        MDFloatLayout:
            MDIcon:
                icon: "history"
                theme_text_color: "Custom"
                text_color: (0, 0.5, 0.55, 1)
                size_hint: None, None
                size: dp(22), dp(22)
                halign: "center"
                valign: "middle"
                pos_hint: {"center_x": .5, "center_y": .5}
                font_size: "21sp"

<MgmtEntityRecycleView>:
    viewclass: 'MgmtEntityRecycleItem'
    RecycleBoxLayout:
        default_size: None, dp(88)
        default_size_hint: 1, None
        size_hint_y: None
        height: self.minimum_height
        orientation: 'vertical'
        spacing: dp(6)
        padding: [dp(2), dp(4)]
'''


class NoMenuTextField(MDTextField):
    def __init__(self, **kwargs):
        kwargs['keyboard_suggestions'] = False
        super().__init__(**kwargs)

    def _show_cut_copy_paste(self, pos, selection, mode=None):
        pass

    def on_double_tap(self):
        pass


class SmartTextField(MDTextField):
    _HARAKAT_RE = re.compile('[\u0610-\u061a\u064b-\u065f\u0670\u06d6-\u06ed]')

    def __init__(self, **kwargs):
        kwargs['keyboard_suggestions'] = False
        kwargs.setdefault('font_name', 'ArabicFont')
        kwargs.setdefault('font_name_hint_text', 'ArabicFont')
        self._raw_text = str(kwargs.get('text', '') or '')
        self._logical_cursor = len(self._raw_text)
        self._expected_visual_col = None
        self._updating_display = False
        self._cursor_ev = None
        self.base_direction = 'ltr'
        self.halign = 'left'
        super().__init__(**kwargs)
        self.font_name = 'ArabicFont'
        self.font_name_hint_text = 'ArabicFont'
        if self._raw_text and not self.password:
            self._update_display()
        elif self.password:
            self._expected_visual_col = len(self._raw_text)
        Clock.schedule_once(self._sync_hint_position, 0)

    def _apply_input_filter(self, substring: str, from_undo: bool = False, base_text: str = None, insert_pos: int = None) -> str:
        flt = getattr(self, 'input_filter', None)
        if not flt or not substring:
            return substring
        if callable(flt):
            return flt(substring, from_undo)
        cur_text = self._raw_text if base_text is None else base_text
        pos = len(cur_text) if insert_pos is None else insert_pos
        if flt == 'int':
            out = []
            has_minus = '-' in cur_text
            for idx, ch in enumerate(substring):
                if ch in '0123456789':
                    out.append(ch)
                elif ch == '-' and pos == 0 and not has_minus and idx == 0 and not out:
                    out.append(ch)
                    has_minus = True
            return ''.join(out)
        if flt == 'float':
            out = []
            has_dot = '.' in cur_text
            has_minus = '-' in cur_text
            for idx, ch in enumerate(substring):
                if ch in '0123456789':
                    out.append(ch)
                elif ch == '.' and not has_dot:
                    out.append(ch)
                    has_dot = True
                elif ch == '-' and pos == 0 and not has_minus and idx == 0 and not out:
                    out.append(ch)
                    has_minus = True
            return ''.join(out)
        return substring

    @classmethod
    def _clean_raw_map(cls, raw: str) -> tuple:
        if not cls._HARAKAT_RE.search(raw):
            return raw, None
        clean_chars = []
        clean_to_raw = []
        for idx, ch in enumerate(raw):
            if _INPUT_RESHAPER.reshape(ch):
                clean_chars.append(ch)
                clean_to_raw.append(idx)
        clean_to_raw.append(len(raw))
        return ''.join(clean_chars), clean_to_raw

    @staticmethod
    def _build_bidi_segments(clean_raw: str) -> tuple:
        n = len(clean_raw)
        if n == 0:
            return False, []
        base_rtl = False
        for ch in clean_raw:
            if ('\u0590' <= ch <= '\u08ff') or ('\ufb50' <= ch <= '\ufeff'):
                base_rtl = True
                break
            if ('A' <= ch <= 'Z') or ('a' <= ch <= 'z'):
                base_rtl = False
                break

        classes = []
        for ch in clean_raw:
            if ('A' <= ch <= 'Z') or ('a' <= ch <= 'z'):
                classes.append('L')
            elif '0' <= ch <= '9':
                classes.append('EN')
            elif ('\u0590' <= ch <= '\u08ff') or ('\ufb50' <= ch <= '\ufeff'):
                classes.append('R')
            else:
                classes.append('N')

        for i in range(n):
            if classes[i] == 'N':
                prev_c = classes[i - 1] if i > 0 else None
                next_c = classes[i + 1] if i + 1 < n else None
                if prev_c == 'L' and next_c == 'L':
                    classes[i] = 'L'
                elif clean_raw[i] in '.,/-:' and prev_c == 'EN' and next_c == 'EN':
                    classes[i] = 'EN'

        segments = []
        i = 0
        while i < n:
            if classes[i] == 'L':
                j = i + 1
                while j < n and classes[j] == 'L':
                    j += 1
                segments.append(('LTR', i, j))
                i = j
            elif classes[i] == 'EN':
                j = i + 1
                while j < n and classes[j] == 'EN':
                    j += 1
                segments.append(('LTR', i, j))
                i = j
            else:
                j = i + 1
                while j < n and classes[j] in ('R', 'N'):
                    j += 1
                segments.append(('RTL', i, j))
                i = j

        ordered = list(reversed(segments)) if base_rtl else segments
        placed = []
        cur_v = 0
        for kind, s, e in ordered:
            seg_len = e - s
            placed.append((kind, s, e, cur_v, cur_v + seg_len))
            cur_v += seg_len
        return base_rtl, placed

    @classmethod
    def _visual_to_logical(cls, v_idx: int, raw: str, visual_text: str) -> int:
        if not raw:
            return 0
        v_idx = max(0, min(len(visual_text), int(v_idx)))
        if not _AR_RAW_RE.search(raw):
            return max(0, min(len(raw), v_idx))

        v_clean = sum(1 for ch in visual_text[:v_idx] if ch != _AR_ANTI_LIGATURE)
        clean_raw, clean_to_raw = cls._clean_raw_map(raw)
        n = len(clean_raw)
        if n == 0:
            return 0
        v_clean = max(0, min(n, v_clean))

        _, placed = cls._build_bidi_segments(clean_raw)
        l_clean = n
        for kind, s, e, vs, ve in placed:
            if vs <= v_clean <= ve:
                if kind == 'LTR':
                    if v_clean == vs and vs > 0:
                        continue
                    l_clean = s + (v_clean - vs)
                else:
                    l_clean = e - (v_clean - vs)
                break

        l_clean = max(0, min(n, l_clean))
        return clean_to_raw[l_clean] if clean_to_raw is not None else l_clean

    @classmethod
    def _logical_to_visual(cls, l_idx: int, raw: str, visual_text: str) -> int:
        if not raw or not visual_text:
            return 0
        l_idx = max(0, min(len(raw), int(l_idx)))
        if not _AR_RAW_RE.search(raw):
            return max(0, min(len(visual_text), l_idx))

        clean_raw, clean_to_raw = cls._clean_raw_map(raw)
        n = len(clean_raw)
        if n == 0:
            return 0
        if clean_to_raw is not None:
            l_clean = 0
            for ci, r_pos in enumerate(clean_to_raw):
                if r_pos <= l_idx:
                    l_clean = ci
                else:
                    break
            l_clean = min(n, l_clean)
        else:
            l_clean = l_idx

        _, placed = cls._build_bidi_segments(clean_raw)
        v_clean = 0
        if l_clean == 0:
            for kind, s, e, vs, ve in placed:
                if s == 0:
                    v_clean = ve if kind == 'RTL' else vs
                    break
        else:
            target_c = l_clean - 1
            for kind, s, e, vs, ve in placed:
                if s <= target_c < e:
                    v_clean = (vs + (l_clean - s)) if kind == 'LTR' else (vs + (e - l_clean))
                    break

        if _AR_ANTI_LIGATURE not in visual_text:
            return max(0, min(len(visual_text), v_clean))

        count = 0
        for idx, ch in enumerate(visual_text):
            if count >= v_clean:
                return idx
            if ch != _AR_ANTI_LIGATURE:
                count += 1
        return len(visual_text)

    def _sync_logical_cursor_from_widget(self):
        if self._cursor_ev is not None:
            return
        cur_v = self.cursor_index()
        if self._expected_visual_col is not None and cur_v == self._expected_visual_col:
            return
        if self._expected_visual_col is None and not self.focus:
            return
        self._logical_cursor = self._visual_to_logical(cur_v, self._raw_text, self.text or '')

    def _get_logical_selection_range(self):
        if not getattr(self, 'selection_text', ''):
            return None
        s_from = self.selection_from
        s_to = self.selection_to
        if s_from == s_to:
            return None
        v_a = min(s_from, s_to)
        v_b = max(s_from, s_to)
        if v_a == 0 and v_b >= len(self.text):
            return 0, len(self._raw_text)
        l_a = self._visual_to_logical(v_a, self._raw_text, self.text or '')
        l_b = self._visual_to_logical(v_b, self._raw_text, self.text or '')
        return min(l_a, l_b), max(l_a, l_b)

    def set_raw_value(self, value: str):
        raw = str(value or '')
        if not self.password and getattr(self, 'input_filter', None):
            raw = self._apply_input_filter(raw, False, base_text='', insert_pos=0)
        self._raw_text = raw
        self._logical_cursor = len(self._raw_text)
        if self.password:
            self._updating_display = True
            try:
                self.text = self._raw_text
                self._expected_visual_col = len(self.text)
            finally:
                self._updating_display = False
            Clock.schedule_once(self._sync_hint_position, 0)
        else:
            self._update_display()

    def insert_text(self, substring, from_undo=False):
        if self.password:
            super().insert_text(substring, from_undo=from_undo)
            self._raw_text = self.text or ''
            self._logical_cursor = self.cursor_index()
            self._expected_visual_col = self._logical_cursor
            return
        if not substring:
            return
        sel = self._get_logical_selection_range()
        if sel is not None:
            lo, hi = sel
            base = self._raw_text[:lo] + self._raw_text[hi:]
            pos = lo
            self.cancel_selection()
        else:
            self._sync_logical_cursor_from_widget()
            pos = max(0, min(len(self._raw_text), self._logical_cursor))
            base = self._raw_text

        filtered = self._apply_input_filter(substring, from_undo, base_text=base, insert_pos=pos)
        if not filtered:
            if sel is not None:
                self._raw_text = base
                self._logical_cursor = pos
                self._update_display()
            return
        self._raw_text = base[:pos] + filtered + base[pos:]
        self._logical_cursor = pos + len(filtered)
        self._update_display()

    def do_backspace(self, from_undo=False, mode='bkspc'):
        if self.password:
            super().do_backspace(from_undo=from_undo, mode=mode)
            self._raw_text = self.text or ''
            self._logical_cursor = self.cursor_index()
            self._expected_visual_col = self._logical_cursor
            return
        if not self._raw_text:
            return
        sel = self._get_logical_selection_range()
        if sel is not None:
            lo, hi = sel
            self.cancel_selection()
            self._raw_text = self._raw_text[:lo] + self._raw_text[hi:]
            self._logical_cursor = lo
            self._update_display()
            return

        self._sync_logical_cursor_from_widget()
        pos = max(0, min(len(self._raw_text), self._logical_cursor))
        if mode == 'del':
            if pos >= len(self._raw_text):
                return
            self._raw_text = self._raw_text[:pos] + self._raw_text[pos + 1:]
            self._logical_cursor = pos
        else:
            if pos <= 0:
                return
            self._raw_text = self._raw_text[:pos - 1] + self._raw_text[pos:]
            self._logical_cursor = pos - 1
        self._update_display()

    def _update_display(self):
        self._updating_display = True
        try:
            self.text = ar_visual(self._raw_text, _INPUT_RESHAPER) if self._raw_text else ''
            self._update_alignment(self._raw_text)
        finally:
            self._updating_display = False
        target_v = self._logical_to_visual(self._logical_cursor, self._raw_text, self.text)
        self._expected_visual_col = target_v
        if self._cursor_ev:
            self._cursor_ev.cancel()
        self._cursor_ev = Clock.schedule_once(lambda dt, tv=target_v: self._apply_visual_cursor(tv), 0)
        Clock.schedule_once(self._sync_hint_position, 0)

    def _apply_visual_cursor(self, target_v: int):
        self._cursor_ev = None
        safe_v = max(0, min(len(self.text), int(target_v)))
        self._expected_visual_col = safe_v
        self.cursor = self.get_cursor_from_index(safe_v)

    def _sync_hint_position(self, dt=0):
        if self.text and not self.focus:
            parent_on_text = getattr(super(), 'on_text', None)
            if callable(parent_on_text):
                parent_on_text(self, self.text)
            set_text_fn = getattr(self, 'set_text', None)
            if callable(set_text_fn):
                set_text_fn(self, self.text)
            set_labels_fn = getattr(self, 'set_objects_labels', None)
            if callable(set_labels_fn):
                set_labels_fn()

    def on_size(self, *args):
        parent_on_size = getattr(super(), 'on_size', None)
        if callable(parent_on_size):
            parent_on_size(*args)
        if self.text:
            Clock.schedule_once(self._sync_hint_position, 0)

    def _set_cursor_to_end(self, dt):
        self._cursor_ev = None
        target_v = self._logical_to_visual(len(self._raw_text), self._raw_text, self.text)
        self._expected_visual_col = target_v
        self.cursor = self.get_cursor_from_index(target_v)

    def _update_alignment(self, text: str):
        if not text:
            self.halign = 'left'
            self.base_direction = 'ltr'
            return
        has_arabic = bool(_AR_RAW_RE.search(text))
        self.halign = 'right' if has_arabic else 'left'
        self.base_direction = 'rtl' if has_arabic else 'ltr'

    def on_password(self, instance, value):
        parent_on_pw = getattr(super(), 'on_password', None)
        if callable(parent_on_pw):
            parent_on_pw(instance, value)
        if not value:
            self._raw_text = self.text or ''
            self._logical_cursor = self.cursor_index()
            self._expected_visual_col = self._logical_cursor

    def get_value(self) -> str:
        if self.password:
            return self.text or self._raw_text
        if not self._raw_text and self.text:
            return self.text
        return self._raw_text

    def clear(self):
        self.set_raw_value('')

    def on_text(self, instance, value):
        parent_on_text = getattr(super(), 'on_text', None)
        if callable(parent_on_text):
            parent_on_text(instance, value)
        if self._updating_display:
            return
        if self.password:
            self._raw_text = value or ''
            self._logical_cursor = len(self._raw_text)
            return
        if value == '' and self._raw_text != '':
            self._raw_text = ''
            self._logical_cursor = 0
            self._expected_visual_col = 0
            self._update_alignment('')


class ProductGridItem(RecycleDataViewBehavior, ButtonBehavior, MDBoxLayout):
    index = None
    product_id = StringProperty('')
    text_name = StringProperty('')
    text_price = StringProperty('')
    image_source = StringProperty('')
    is_exhausted = BooleanProperty(False)
    has_promo = BooleanProperty(False)
    product_data = ObjectProperty(None, allownone=True)

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._touch_cancelled = False
        self._touch_start_pos = None
        self._last_tap_ts = 0.0

    def refresh_view_attrs(self, rv, index, data):
        self.index = index
        self.state = 'normal'
        self._touch_cancelled = False
        self._touch_start_pos = None
        self.product_id = str(data.get('product_id', ''))
        self.text_name = data.get('name_display', '')
        self.text_price = data.get('price_display', '')
        self.is_exhausted = data.get('is_exhausted', False)
        self.has_promo = data.get('has_promo', False)
        self.product_data = data.get('raw_data')

        new_src = data.get('image_url', '')
        if new_src and (not os.path.isfile(new_src) or os.path.getsize(new_src) <= 0):
            new_src = ''
            data['image_url'] = ''

        if not new_src:
            img_fname = data.get('image_filename', '')
            if img_fname:
                app = MDApp.get_running_app()
                if app:
                    cached = app.ensure_product_image(self.product_id, img_fname)
                    if cached and os.path.isfile(cached) and os.path.getsize(cached) > 0:
                        new_src = cached
                        data['image_url'] = cached

        if self.image_source != new_src:
            self.image_source = new_src
        return super().refresh_view_attrs(rv, index, data)

    def on_touch_down(self, touch):
        if self.disabled or touch.is_mouse_scrolling:
            return False
        if 'button' in touch.profile and touch.button != 'left':
            return False
        if not self.collide_point(*touch.pos):
            return False
        if self in touch.ud:
            return False
        touch.grab(self)
        touch.ud[self] = True
        self._touch_cancelled = False
        self._touch_start_pos = touch.pos
        self.last_touch = touch
        self.state = 'down'
        self.dispatch('on_press')
        return True

    def on_touch_move(self, touch):
        if touch.grab_current is self:
            if not self._touch_cancelled and self._touch_start_pos:
                dx = abs(touch.x - self._touch_start_pos[0])
                dy = abs(touch.y - self._touch_start_pos[1])
                if dx > dp(14) or dy > dp(14) or not self.collide_point(*touch.pos):
                    self._touch_cancelled = True
                    self.state = 'normal'
            return True
        return False

    def on_touch_up(self, touch):
        if touch.grab_current is not self:
            return False
        touch.ungrab(self)
        was_cancelled = self._touch_cancelled
        self._touch_cancelled = False
        self._touch_start_pos = None
        self.last_touch = touch
        self.state = 'normal'
        if not was_cancelled and self.collide_point(*touch.pos):
            self.dispatch('on_release')
        return True

    def on_release(self):
        now = time.time()
        if now - self._last_tap_ts < 0.35:
            return
        self._last_tap_ts = now
        app = MDApp.get_running_app()
        if not app:
            return
        if self.is_exhausted:
            app.notify("Ce plat est épuisé pour aujourd'hui.", 'error')
            return
        if getattr(app, 'dialog_note', None) and getattr(app.dialog_note, '_window', None):
            return
        if self.product_data:
            app.open_add_note_dialog(self.product_data)


class ManageProductItem(RecycleDataViewBehavior, MDBoxLayout):
    index = None
    product_id = StringProperty('')
    text_name = StringProperty('')
    text_price = StringProperty('')
    text_stock = StringProperty('')
    icon_name = StringProperty('silverware-fork-knife')
    icon_color = ListProperty([0.09, 0.44, 0.84, 1])
    price_color = ListProperty([0.06, 0.56, 0.24, 1])
    stock_color = ListProperty([0.15, 0.2, 0.25, 1])
    stock_bg = ListProperty([0.94, 0.95, 0.97, 1])
    thumb_bg = ListProperty([0.94, 0.96, 1, 1])
    image_source = StringProperty('')
    is_exhausted = BooleanProperty(False)
    product_data = ObjectProperty(None, allownone=True)

    def refresh_view_attrs(self, rv, index, data):
        self.index = index
        self.product_id = str(data.get('product_id', ''))
        self.text_name = data.get('text_name', '')
        self.text_price = data.get('text_price', '')
        self.text_stock = data.get('text_stock', '')
        self.icon_name = data.get('icon_name', 'silverware-fork-knife')
        self.icon_color = data.get('icon_color', [0.09, 0.44, 0.84, 1])
        self.price_color = data.get('price_color', [0.06, 0.56, 0.24, 1])
        self.stock_color = data.get('stock_color', [0.15, 0.2, 0.25, 1])
        self.stock_bg = data.get('stock_bg', [0.94, 0.95, 0.97, 1])
        self.thumb_bg = data.get('thumb_bg', [0.94, 0.96, 1, 1])
        self.is_exhausted = bool(data.get('is_exhausted', False))
        self.product_data = data.get('raw_data')

        new_src = data.get('image_url', '')
        if new_src and (not os.path.isfile(new_src) or os.path.getsize(new_src) <= 0):
            new_src = ''
            data['image_url'] = ''
        if not new_src:
            img_fname = data.get('image_filename', '')
            if img_fname:
                app = MDApp.get_running_app()
                if app:
                    cached = app.ensure_product_image(self.product_id, img_fname)
                    if cached and os.path.isfile(cached) and os.path.getsize(cached) > 0:
                        new_src = cached
                        data['image_url'] = cached
        if self.image_source != new_src:
            self.image_source = new_src
        return super().refresh_view_attrs(rv, index, data)

    def on_tap(self):
        app = MDApp.get_running_app()
        if app and self.product_data:
            app.show_manage_product_dialog(self.product_data)

    def on_toggle_status(self):
        app = MDApp.get_running_app()
        if app and self.product_data:
            app.toggle_product_availability(self.product_data)

    def on_zoom(self):
        if self.image_source:
            app = MDApp.get_running_app()
            if app:
                app.show_zoomed_image(self.image_source, self.text_name)
        else:
            self.on_tap()


class TableRecycleItem(RecycleDataViewBehavior, ButtonBehavior, MDBoxLayout):
    table_id = NumericProperty(0)
    text_name = StringProperty('')
    text_info = StringProperty('')
    icon_name = StringProperty('table-furniture')
    card_bg_color = ListProperty([0.3, 0.7, 0.3, 1])
    text_color = ListProperty([1, 1, 1, 1])
    show_megaphone = BooleanProperty(False)
    is_split_chairs = BooleanProperty(False)
    table_data = ObjectProperty(None, allownone=True)

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._long_press_event = None
        self._long_press_triggered = False
        self._seat_lp_event = None
        self._seat_lp_triggered = False
        self._child_touch_handled = False
        self._last_chairs_sig = None

    def refresh_view_attrs(self, rv, index, data):
        if self._long_press_event:
            Clock.unschedule(self._long_press_event)
            self._long_press_event = None
        if self._seat_lp_event:
            Clock.unschedule(self._seat_lp_event)
            self._seat_lp_event = None
        self._long_press_triggered = False
        self._seat_lp_triggered = False

        self.table_id = data.get('table_id', 0)
        self.text_name = data.get('text_name', '')
        self.text_info = data.get('text_info', '')
        self.icon_name = data.get('icon_name', 'table-furniture')
        self.card_bg_color = data.get('card_bg_color', [0.3, 0.7, 0.3, 1])
        self.text_color = data.get('text_color', [1, 1, 1, 1])
        self.show_megaphone = data.get('show_megaphone', False)
        self.is_split_chairs = data.get('is_split_chairs', False)
        self.table_data = data.get('raw_table')

        res = super().refresh_view_attrs(rv, index, data)
        if self.is_split_chairs:
            chairs_count = data.get('chairs_count', 4)
            occupied_tuple = tuple(sorted(data.get('occupied_seats', [])))
            sig = (self.table_id, chairs_count, occupied_tuple)
            if sig != self._last_chairs_sig:
                self._last_chairs_sig = sig
                self._rebuild_split_chairs(chairs_count, set(occupied_tuple))
        elif self._last_chairs_sig is not None:
            self._last_chairs_sig = None
            if 'chairs_grid' in self.ids:
                self.ids.chairs_grid.clear_widgets()
        return res

    def _rebuild_split_chairs(self, chair_count: int, occupied_set: set):
        grid = self.ids.get('chairs_grid')
        if not grid:
            return
        grid.clear_widgets()
        count = max(1, chair_count)
        grid.cols = 3 if count > 4 else 2
        for i in range(1, count + 1):
            is_busy = i in occupied_set
            seat_color = (0.85, 0.25, 0.25, 1) if is_busy else (0.18, 0.65, 0.34, 1)
            seat_card = MDCard(md_bg_color=seat_color, radius=[8], elevation=0, ripple_behavior=True)

            def on_seat_press(inst, s=i, busy=is_busy):
                if self._seat_lp_event:
                    Clock.unschedule(self._seat_lp_event)
                self._seat_lp_triggered = False
                if busy:
                    self._seat_lp_event = Clock.schedule_once(
                        lambda dt, seat_n=s, card_ref=inst: self._on_chair_long_press(card_ref, seat_n),
                        0.7,
                    )

            def on_seat_release(inst, s=i):
                if self._seat_lp_event:
                    Clock.unschedule(self._seat_lp_event)
                    self._seat_lp_event = None
                if self._seat_lp_triggered:
                    self._seat_lp_triggered = False
                    return
                self._on_chair_tap(s)

            seat_card.bind(on_press=on_seat_press, on_release=on_seat_release)
            seat_card.add_widget(
                MDLabel(
                    text=str(i),
                    halign='center',
                    valign='middle',
                    theme_text_color='Custom',
                    text_color=(1, 1, 1, 1),
                    bold=True,
                )
            )
            grid.add_widget(seat_card)

    def _on_chair_long_press(self, card_ref, seat_num: int):
        if getattr(card_ref, 'state', 'normal') != 'down':
            return
        self._seat_lp_triggered = True
        app = MDApp.get_running_app()
        if app and self.table_data and not app.move_mode:
            app.initiate_move_direct(self.table_data, seat_num)

    def _on_chair_tap(self, seat_num: int):
        app = MDApp.get_running_app()
        if not app or not self.table_data:
            return
        if app.move_mode:
            app.process_destination_selection(self.table_data, preferred_seat=seat_num)
        else:
            app.current_table = self.table_data
            app.open_seat_order(seat_num)

    def on_megaphone_tap(self):
        app = MDApp.get_running_app()
        if app and self.table_data:
            app.mark_table_ready(self.table_data['id'], self.table_data['name'])

    def on_touch_down(self, touch):
        if not self.collide_point(*touch.pos):
            return False
        btn_mega = self.ids.get('btn_megaphone')
        if self.show_megaphone and btn_mega and btn_mega.collide_point(*touch.pos):
            self._child_touch_handled = True
            return MDBoxLayout.on_touch_down(self, touch)
        if self.is_split_chairs:
            grid = self.ids.get('chairs_grid')
            if grid and grid.collide_point(*touch.pos):
                for child in grid.children:
                    if child.collide_point(*touch.pos):
                        self._child_touch_handled = True
                        return MDBoxLayout.on_touch_down(self, touch)
        self._child_touch_handled = False
        return super().on_touch_down(touch)

    def on_touch_up(self, touch):
        if self._child_touch_handled:
            self._child_touch_handled = False
            return MDBoxLayout.on_touch_up(self, touch)
        return super().on_touch_up(touch)

    def on_press(self):
        self._long_press_triggered = False
        if self._long_press_event:
            Clock.unschedule(self._long_press_event)
        self._long_press_event = Clock.schedule_once(self._on_long_press, 0.75)
        return super().on_press()

    def _on_long_press(self, dt):
        if self.state != 'down':
            return
        self._long_press_triggered = True
        app = MDApp.get_running_app()
        if app and self.table_data and not app.move_mode:
            app.initiate_move(self.table_data)

    def on_release(self):
        if self._long_press_event:
            Clock.unschedule(self._long_press_event)
            self._long_press_event = None
        if not self._long_press_triggered and self.table_data:
            app = MDApp.get_running_app()
            if app:
                app.handle_table_card_tap(self.table_data)
        self._long_press_triggered = False
        return super().on_release()


class HistoryRecycleItem(RecycleDataViewBehavior, MDCard):
    index = None
    text_type = StringProperty('')
    text_ref = StringProperty('')
    text_entity = StringProperty('')
    text_date = StringProperty('')
    text_amount = StringProperty('')
    icon_name = StringProperty('file')
    icon_color = ColorProperty([0, 0, 0, 1])
    bg_color = ColorProperty([1, 1, 1, 1])
    item_data = ObjectProperty(None, allownone=True)
    is_local = BooleanProperty(False)
    key = StringProperty('')

    def refresh_view_attrs(self, rv, index, data):
        self.index = index
        self.text_type = ar_visual(data.get('type_str', ''))
        self.text_ref = ar_visual(data.get('ref_str', ''))
        self.text_entity = ar_visual(data.get('entity_str', ''))
        self.text_date = data.get('date_str', '')
        self.text_amount = data.get('amount_text', '')
        self.icon_name = data.get('icon', 'file')
        self.icon_color = data.get('icon_color', [0, 0, 0, 1])
        self.bg_color = data.get('bg_color', [1, 1, 1, 1])
        self.item_data = data.get('raw_data')
        self.is_local = bool(data.get('is_local', False))
        self.key = data.get('key', '')
        return super().refresh_view_attrs(rv, index, data)

    def on_tap(self):
        app = MDApp.get_running_app()
        if not app:
            return
        if self.is_local and self.key:
            app.handle_pending_item(self.key)
        elif self.item_data:
            app.handle_server_history_item(self.item_data)


class MgmtEntityRecycleItem(RecycleDataViewBehavior, MDCard):
    index = None
    text_name = StringProperty('')
    text_balance = StringProperty('')
    bg_color = ColorProperty([1, 1, 1, 1])
    entity_data = ObjectProperty(None, allownone=True)
    _long_press_event = None
    _is_long_press = False
    _start_pos = (0, 0)

    def refresh_view_attrs(self, rv, index, data):
        self.index = index
        self.text_name = ar_visual(data.get('raw_name', ''))
        self.text_balance = data.get('balance_text', '')
        self.bg_color = data.get('bg_color', [1, 1, 1, 1])
        self.entity_data = data.get('raw_data')
        return super().refresh_view_attrs(rv, index, data)

    def _cancel_long_press(self):
        if self._long_press_event:
            self._long_press_event.cancel()
            self._long_press_event = None

    def on_touch_down(self, touch):
        if self.collide_point(*touch.pos):
            self._is_long_press = False
            self._cancel_long_press()
            btn_hist = self.ids.get('btn_hist')
            if not (btn_hist and btn_hist.collide_point(*touch.pos)):
                self._start_pos = touch.pos
                self._long_press_event = Clock.schedule_once(lambda dt: self._trigger_long_press(), 0.55)
        return super().on_touch_down(touch)

    def on_touch_move(self, touch):
        if self._long_press_event:
            if abs(touch.x - self._start_pos[0]) > dp(20) or abs(touch.y - self._start_pos[1]) > dp(20):
                self._cancel_long_press()
        return super().on_touch_move(touch)

    def on_touch_up(self, touch):
        self._cancel_long_press()
        if self._is_long_press:
            self._is_long_press = False
            self.state = 'normal'
            touch.ungrab(self)
            return True
        return super().on_touch_up(touch)

    def _trigger_long_press(self):
        self._long_press_event = None
        app = MDApp.get_running_app()
        if app and getattr(app, 'entity_hist_dialog', None) and app.entity_hist_dialog.parent:
            return
        self._is_long_press = True
        self.state = 'normal'
        if app and self.entity_data:
            app.open_entity_edit_menu(self.entity_data)

    def on_pay(self):
        self._cancel_long_press()
        if self._is_long_press:
            return
        app = MDApp.get_running_app()
        if app and getattr(app, 'options_dialog', None) and app.options_dialog.parent:
            return
        if app and self.entity_data:
            app.start_direct_payment_from_manager(self.entity_data)

    def on_history(self):
        self._cancel_long_press()
        self._is_long_press = False
        self.state = 'normal'
        app = MDApp.get_running_app()
        if app and self.entity_data:
            app.open_entity_history_dialog(self.entity_data)


class _SmoothRecycleView(RecycleView):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.data = []
        self.loading_lock = False
        self._restoring_scroll = False
        self._scroll_gen = 0
        self.do_scroll_x = False
        self.do_scroll_y = True
        self.scroll_type = ['bars', 'content']
        self.bar_width = dp(6)
        self.scroll_distance = dp(8)
        self.scroll_timeout = 180
        self.scroll_wheel_distance = dp(72)
        Clock.schedule_once(self._configure_scroll_effect, 0)

    def _configure_scroll_effect(self, dt=0):
        if hasattr(self, 'effect_y') and self.effect_y:
            self.effect_y.friction = 0.07
            if hasattr(self.effect_y, 'min_velocity'):
                self.effect_y.min_velocity = dp(8)

    def on_scroll_move(self, touch):
        res = super().on_scroll_move(touch)
        self._clamp_velocity()
        return res

    def on_touch_up(self, touch):
        res = super().on_touch_up(touch)
        self._clamp_velocity()
        return res

    def _clamp_velocity(self):
        if hasattr(self, 'effect_y') and self.effect_y:
            max_v = dp(3200)
            vel = getattr(self.effect_y, 'velocity', 0)
            if vel > max_v:
                self.effect_y.velocity = max_v
            elif vel < -max_v:
                self.effect_y.velocity = -max_v


class ProductGridRV(_SmoothRecycleView):
    def on_scroll_y(self, instance, value):
        if getattr(self, '_restoring_scroll', False):
            return
        app = MDApp.get_running_app()
        if not app:
            return
        if (
            value <= 0.15
            and not self.loading_lock
            and not getattr(app, 'is_loading_more_order', False)
            and len(self.data) >= 16
        ):
            if getattr(app, 'order_page_offset', 0) < len(getattr(app, 'order_products_source', [])):
                self.loading_lock = True
                app.load_more_order_products()


class ManageProductRV(_SmoothRecycleView):
    def on_scroll_y(self, instance, value):
        if getattr(self, '_restoring_scroll', False):
            return
        app = MDApp.get_running_app()
        if not app:
            return
        if (
            value <= 0.15
            and not self.loading_lock
            and not getattr(app, 'is_loading_more_manage', False)
            and len(self.data) >= 15
        ):
            if getattr(app, 'manage_page_offset', 0) < len(getattr(app, 'manage_products_source', [])):
                self.loading_lock = True
                app.load_more_manage_products()


class TableRecycleView(_SmoothRecycleView):
    pass


class HistoryRecycleView(_SmoothRecycleView):
    def on_scroll_y(self, instance, value):
        if getattr(self, '_restoring_scroll', False):
            return
        app = MDApp.get_running_app()
        if not app:
            return
        if value <= 0.15 and not self.loading_lock and len(self.data) >= 15:
            if self is getattr(app, 'rv_history', None):
                if not getattr(app, 'is_loading_more_history', False) and getattr(app, 'history_page_offset', 0) < len(getattr(app, 'history_list_source', [])):
                    self.loading_lock = True
                    app.load_more_history()
            elif self is getattr(app, 'rv_entity_history', None):
                if not getattr(app, 'is_loading_more_eh', False) and getattr(app, 'eh_page_offset', 0) < len(getattr(app, 'eh_list_source', [])):
                    self.loading_lock = True
                    app.load_more_entity_history()


class MgmtEntityRecycleView(_SmoothRecycleView):
    pass


class CartItemCard(MDCard):

    def __init__(self, item: dict, app_ref, **kwargs):
        super().__init__(**kwargs)
        self.item = item
        self.app = app_ref
        self._is_removing = False
        self.orientation = 'vertical'
        self.padding = [dp(12), dp(12)]
        self.spacing = dp(10)
        self.size_hint_y = None
        self.adaptive_height = True
        self.radius = [16]
        self.elevation = 0
        self.md_bg_color = (1, 1, 1, 1)
        self.line_color = (0.87, 0.89, 0.94, 1)
        self.line_width = 1

        top_row = MDBoxLayout(
            orientation='horizontal',
            size_hint_y=None,
            adaptive_height=True,
            spacing=dp(10),
        )
        badge = self.app._ui_icon_pill(
            'food-variant',
            (0.92, 0.95, 1, 1),
            (0.09, 0.44, 0.84, 1),
            size_dp=42,
            radius=12,
            icon_size='22sp',
        )
        top_row.add_widget(badge)

        raw_name = str(item.get('name', ''))
        is_arabic = bool(_AR_RAW_RE.search(raw_name))
        self.name_align = 'right' if is_arabic else 'left'

        self.name_lbl = self.app._ui_wrap_label(
            ar_visual(raw_name),
            font_style='Subtitle1',
            halign=self.name_align,
            bold=True,
            theme_color='Primary',
            min_h=24,
        )
        self.name_lbl.font_size = '15.5sp'
        self.name_lbl.max_lines = 3
        self.name_lbl.pos_hint = {'center_y': 0.5}
        top_row.add_widget(self.name_lbl)

        qty_card = MDCard(
            size_hint=(None, None),
            size=(dp(108), dp(40)),
            radius=[11],
            md_bg_color=(0.94, 0.95, 0.98, 1),
            line_color=(0.85, 0.88, 0.93, 1),
            line_width=1,
            elevation=0,
            pos_hint={'center_y': 0.5},
        )
        qty_layout = MDBoxLayout(orientation='horizontal', spacing=0, padding=0)
        btn_minus = MDIconButton(
            icon='minus',
            icon_size='18sp',
            theme_text_color='Custom',
            text_color=(0.82, 0.12, 0.12, 1),
            on_release=self.decrease_qty,
            pos_hint={'center_y': 0.5},
            size_hint_x=0.33,
        )
        self.lbl_qty = MDLabel(
            text=FinancialEngine.format_qty(item.get('qty', 1)),
            halign='center',
            valign='middle',
            bold=True,
            font_style='Subtitle1',
            theme_text_color='Primary',
            pos_hint={'center_y': 0.5},
            size_hint_x=0.34,
        )
        btn_plus = MDIconButton(
            icon='plus',
            icon_size='18sp',
            theme_text_color='Custom',
            text_color=(0.04, 0.58, 0.22, 1),
            on_release=self.increase_qty,
            pos_hint={'center_y': 0.5},
            size_hint_x=0.33,
        )
        qty_layout.add_widget(btn_minus)
        qty_layout.add_widget(self.lbl_qty)
        qty_layout.add_widget(btn_plus)
        qty_card.add_widget(qty_layout)
        top_row.add_widget(qty_card)
        self.add_widget(top_row)

        self.note_container = MDBoxLayout(
            orientation='vertical',
            size_hint_y=None,
            height=0,
            opacity=0,
        )
        self.note_card = MDCard(
            orientation='horizontal',
            size_hint=(1, None),
            adaptive_height=True,
            radius=[10],
            elevation=0,
            md_bg_color=(1, 0.97, 0.90, 1),
            line_color=(0.94, 0.82, 0.60, 1),
            line_width=1,
            padding=[dp(10), dp(6)],
            spacing=dp(8),
        )
        self.note_card.add_widget(
            MDIcon(
                icon='note-text-outline',
                theme_text_color='Custom',
                text_color=(0.75, 0.44, 0.04, 1),
                font_size='17sp',
                size_hint=(None, None),
                size=(dp(18), dp(18)),
                pos_hint={'center_y': 0.5},
            )
        )
        self.note_lbl = self.app._ui_wrap_label(
            '',
            font_style='Caption',
            halign=self.name_align,
            bold=True,
            theme_color='Custom',
            text_color=(0.55, 0.34, 0.04, 1),
            min_h=18,
        )
        self.note_card.add_widget(self.note_lbl)
        self.note_card.bind(
            height=lambda inst, h: setattr(self.note_container, 'height', max(dp(32), h))
            if self.note_container.opacity == 1
            else None
        )
        self.add_widget(self.note_container)

        price_row = MDBoxLayout(orientation='horizontal', size_hint_y=None, height=dp(26), spacing=dp(8))
        self.unit_price_lbl = MDLabel(
            text='Prix : 0,00 DA',
            font_style='Caption',
            bold=True,
            theme_text_color='Secondary',
            halign='left',
            valign='middle',
            size_hint_x=0.48,
            max_lines=1,
        )
        self.line_total_lbl = MDLabel(
            text='Total : 0,00 DA',
            font_style='Subtitle1',
            bold=True,
            theme_text_color='Custom',
            text_color=(0.04, 0.58, 0.22, 1),
            halign='right',
            valign='middle',
            size_hint_x=0.52,
            max_lines=1,
        )
        price_row.add_widget(self.unit_price_lbl)
        price_row.add_widget(self.line_total_lbl)
        self.add_widget(price_row)

        self.add_widget(MDSeparator(height=dp(1), color=(0.92, 0.93, 0.96, 1)))

        actions_row = MDBoxLayout(orientation='horizontal', size_hint_y=None, height=dp(38), spacing=dp(8))
        btn_edit_note = self.app._ui_card_btn(
            'Note cuisine',
            (0.91, 0.95, 1, 1),
            text_color=(0.09, 0.44, 0.84, 1),
            icon='pencil-outline',
            height=38,
            radius=10,
            size_hint_x=0.48,
            font_size='13sp',
            border_color=(0.76, 0.86, 0.97, 1),
            on_release=lambda x: self.app.open_edit_note_dialog(self.item, self),
        )
        btn_addons = self.app._ui_card_btn(
            'Suppléments',
            (1, 0.95, 0.88, 1),
            text_color=(0.82, 0.40, 0.0, 1),
            icon='plus-circle-outline',
            height=38,
            radius=10,
            size_hint_x=0.52,
            font_size='13sp',
            border_color=(0.95, 0.80, 0.60, 1),
            on_release=lambda x: self.app.open_addons_dialog(self.item, self),
        )
        actions_row.add_widget(btn_edit_note)
        actions_row.add_widget(btn_addons)
        self.add_widget(actions_row)

        self.refresh_card(update_totals=False)

    def refresh_card(self, update_totals: bool = True):
        self.name_lbl.text = ar_visual(self.item.get('name', ''))
        raw_note = str(self.item.get('note', '') or '').strip()
        if raw_note:
            self.note_lbl.text = ar_visual(f'Note : {raw_note}')
            self.note_container.opacity = 1
            if self.note_card.parent is not self.note_container:
                self.note_container.clear_widgets()
                self.note_container.add_widget(self.note_card)
            self.note_container.height = max(dp(32), self.note_card.height)
        else:
            self.note_lbl.text = ''
            self.note_container.height = 0
            self.note_container.opacity = 0
            if self.note_card.parent:
                self.note_container.remove_widget(self.note_card)
        self.recalculate_price(update_totals=update_totals)

    def recalculate_price(self, update_totals: bool = True):
        qty = FinancialEngine.to_decimal(self.item.get('qty', 1))
        specials = self.item.get('special_prices') or []
        base_price = FinancialEngine.to_decimal(self.item.get('original_unit_price', self.item.get('price', 0)))
        addons_total = FinancialEngine.to_decimal(self.item.get('addons_total', 0))
        new_base_unit_price = base_price
        is_special = False
        if specials:
            sorted_specials = sorted(
                specials,
                key=lambda x: FinancialEngine.to_decimal(x.get('qty', x.get('quantity_threshold', 0))),
                reverse=True,
            )
            for sp in sorted_specials:
                thresh = FinancialEngine.to_decimal(sp.get('qty', sp.get('quantity_threshold', 0)))
                if thresh > 0 and qty >= thresh:
                    sp_price = FinancialEngine.to_decimal(sp.get('price', 0))
                    sp_type = str(sp.get('type', sp.get('price_type', 'UNIT'))).strip().upper()
                    new_base_unit_price = (sp_price / thresh) if sp_type == 'TOTAL' else sp_price
                    is_special = True
                    break

        new_unit_price = (new_base_unit_price + addons_total).quantize(Decimal('0.000001'), rounding=ROUND_HALF_UP)
        self.item['price'] = float(new_unit_price)
        self.item['is_special_price'] = is_special
        line_total = FinancialEngine.quantize_money(new_unit_price * qty)
        self.unit_price_lbl.text = f'Prix : {FinancialEngine.format_money(new_unit_price)}'
        self.line_total_lbl.text = f'Total : {FinancialEngine.format_money(line_total)}'
        if update_totals:
            self.app.update_cart_totals_live()

    def increase_qty(self, instance):
        if getattr(self, '_is_removing', False):
            return
        new_q = FinancialEngine.quantize_qty(FinancialEngine.to_decimal(self.item.get('qty', 1)) + Decimal('1'))
        self.item['qty'] = float(new_q)
        self.lbl_qty.text = FinancialEngine.format_qty(new_q)
        self.recalculate_price()

    def decrease_qty(self, instance):
        if getattr(self, '_is_removing', False):
            return
        new_q = FinancialEngine.quantize_qty(FinancialEngine.to_decimal(self.item.get('qty', 1)) - Decimal('1'))
        if new_q > 0:
            self.item['qty'] = float(new_q)
            self.lbl_qty.text = FinancialEngine.format_qty(new_q)
            self.recalculate_price()
        else:
            self._is_removing = True
            self.disabled = True
            Clock.schedule_once(lambda dt: self.app.remove_from_cart(self.item, self), 0)


# ================================== 7. APPLICATION PRINCIPALE ======================================

class RestaurantApp(MDApp):
    is_admin_mode = BooleanProperty(False)

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.cart = []
        self.all_products = []
        self.all_clients = []
        self.all_suppliers = []
        self.available_categories = ['Tout']
        self.current_selected_category = 'Tout'
        self.manage_selected_category = FAM_ALL

        self.current_table = None
        self.current_seat = 0
        self.has_saved_server_order = False

        self.local_server_ip = '192.168.1.100'
        self.external_server_ip = ''
        self.active_server_ip = '192.168.1.100'
        self.last_ping = 0
        self.is_server_reachable = False
        self.is_offline_mode = False
        self.sync_paused = False

        self.current_user_name = 'ADMIN'
        self.current_user_role = ''
        self.current_mode = 'resto_order'
        self.selected_entity = None

        self.editing_transaction_key = None
        self.current_editing_server_id = None
        self.current_editing_date = None

        self.is_sending_order = False
        self.is_transaction_in_progress = False
        self.is_syncing_offline = False
        self.request_pending = False

        self.order_tracking_enabled = False
        self.tv_display_enabled = False
        self._tracking_config_fetched = False

        self.move_mode = False
        self.move_source_data = None
        self._last_tables_sig = None

        self.current_entity_type_mgmt = 'account'
        self.current_entity_sort = 'name'
        self.current_history_filter = 'ALL'
        self.admin_start_date = datetime.now().strftime('%Y-%m-%d')
        self.admin_end_date = self.admin_start_date

        self.history_list_source = []
        self.history_page_offset = 0
        self.is_loading_more_history = False
        self._history_seq = 0
        self._history_local_rows = []

        self.eh_list_source = []
        self.eh_page_offset = 0
        self.is_loading_more_eh = False
        self._eh_seq = 0

        self.offline_store = None
        self.cache_store = None
        self.store = None
        self.image_cache = None
        self.image_executor = concurrent.futures.ThreadPoolExecutor(max_workers=5)
        self.active_downloads = set()
        self._toggling_prod_ids = set()

        self._notify_event = None
        self._heartbeat_event = None
        self._refresh_tables_event = None
        self._admin_refresh_event = None
        self._search_timer = None
        self._manage_search_timer = None
        self._entity_search_event = None
        self._last_store_info_fetch = 0
        self._last_click_time = 0

        self.status_bar_bg = None
        self.status_bar_icon = None
        self.status_bar_label = None

        self.dialog = None
        self.dialog_chairs = None
        self.dialog_restaurants = None
        self.dialog_edit_srv = None
        self.dialog_select_resto = None
        self.dialog_note = None
        self.dialog_edit_note = None
        self.dialog_move_select = None
        self.dialog_empty_options = None
        self.dialog_pending = None
        self.dialog_qs = None
        self.dialog_categories = None
        self.addons_dialog = None
        self.download_dialog = None
        self.pdf_ready_dialog = None
        self.dialog_vr_info = None
        self.activation_dialog_ref = None
        self.pending_dialog = None
        self.srv_dialog = None
        self.entity_hist_dialog = None
        self.mgmt_dialog = None
        self.ae_dialog = None
        self.options_dialog = None
        self.simple_pay_dialog = None
        self.note_dialog = None
        self.expense_dialog = None
        self.history_exp_dialog = None
        self.exp_cat_dialog = None
        self.zoom_dialog = None
        self.filter_dialog = None
        self.family_dialog = None
        self.hist_filter_dialog = None
        self._active_filter_dialog = None
        self.smart_pdf_dialog = None
        self.server_alert_dialog = None
        self.login_error_dialog = None
        self.logout_diag = None
        self.exit_dialog = None
        self.del_exp_dialog = None
        self.confirm_del_dialog = None
        self.del_confirm_dialog = None
        self.del_conf_dialog = None

    @property
    def api_base(self) -> str:
        return ApiClient.build_base_url(self.active_server_ip)

    def fix_text(self, text) -> str:
        return ar_visual(text)

    def _fit_dialog(self, dlg, top_pad: float = 16, side_pad: float = 14, bottom_pad: float = 12, spacer_top: float = 8):
        if not dlg:
            return
        try:
            if 'container' in dlg.ids:
                dlg.ids.container.padding = [dp(side_pad), dp(top_pad), dp(side_pad), dp(bottom_pad)]
            if 'spacer_top_box' in dlg.ids:
                dlg.ids.spacer_top_box.padding = [0, dp(spacer_top), 0, 0]
        except Exception:
            pass

    def _bind_card_focus(self, card, field, excluded_widgets=()):
        def _on_down(inst, touch):
            if not inst.collide_point(*touch.pos):
                return False
            for ex in excluded_widgets:
                if ex is not None and ex.collide_point(*touch.pos):
                    return False
            if not getattr(field, 'disabled', False) and not field.collide_point(*touch.pos):
                Clock.schedule_once(lambda dt: setattr(field, 'focus', True), 0)
            return False

        card.bind(on_touch_down=_on_down)

    def _ui_card_btn(
        self,
        text: str,
        bg_color,
        text_color=(1, 1, 1, 1),
        icon: str | None = None,
        height: float = 48,
        radius: float = 12,
        size_hint_x: float = 1,
        font_size: str = '14.5sp',
        border_color=None,
        elevation: int = 0,
        on_release=None,
    ) -> MDCard:
        btn = MDCard(
            orientation='horizontal',
            size_hint_x=size_hint_x,
            size_hint_y=None,
            height=dp(height),
            radius=[radius],
            elevation=elevation,
            md_bg_color=bg_color,
            ripple_behavior=True,
            spacing=dp(6),
            padding=[dp(8), 0],
        )
        if border_color is not None:
            btn.line_color = border_color
            btn.line_width = 1
        if on_release is not None:
            btn.bind(on_release=on_release)

        try:
            base_sp = float(str(font_size).lower().replace('sp', '').replace('dp', '').strip())
        except Exception:
            base_sp = 14.5

        btn.add_widget(MDBoxLayout())
        ico = None
        if icon:
            ico = MDIcon(
                icon=icon,
                theme_text_color='Custom',
                text_color=text_color,
                font_size='18sp',
                size_hint=(None, None),
                size=(dp(20), dp(20)),
                halign='center',
                valign='middle',
                pos_hint={'center_y': 0.5},
            )
            btn._ico = ico
            btn.add_widget(ico)
        lbl = MDLabel(
            text=text,
            bold=True,
            font_size=font_size,
            theme_text_color='Custom',
            text_color=text_color,
            size_hint=(None, None),
            max_lines=1,
            shorten_from='right',
            halign='center',
            valign='middle',
            pos_hint={'center_y': 0.5},
        )
        btn._lbl = lbl
        btn._last_fit_sig = None
        btn.add_widget(lbl)
        btn.add_widget(MDBoxLayout())

        def _sync_btn_fit(*_):
            if btn.width <= 0:
                return
            sig = (round(btn.width, 1), lbl.text)
            if sig == btn._last_fit_sig:
                return
            btn._last_fit_sig = sig
            pad_x = (btn.padding[0] + btn.padding[2]) if len(btn.padding) >= 4 else (btn.padding[0] * 2)
            ico_w = (ico.width + btn.spacing) if ico is not None else 0
            max_lbl_w = max(dp(10), btn.width - pad_x - ico_w)
            cur_sp = base_sp
            min_sp = max(9.5, base_sp - 4.5)
            lbl.shorten = False
            lbl.text_size = (None, None)
            lbl.font_size = f'{cur_sp}sp'
            lbl.texture_update()
            nat_w, nat_h = lbl.texture_size
            while nat_w > max_lbl_w and cur_sp > min_sp:
                cur_sp = max(min_sp, cur_sp - 0.5)
                lbl.font_size = f'{cur_sp}sp'
                lbl.texture_update()
                nat_w, nat_h = lbl.texture_size
            lbl.height = max(dp(20), nat_h)
            if nat_w > max_lbl_w:
                lbl.width = max_lbl_w
                lbl.text_size = (max_lbl_w, None)
                lbl.shorten = True
            else:
                lbl.width = nat_w
                lbl.text_size = (None, None)
                lbl.shorten = False

        btn.bind(width=_sync_btn_fit)
        lbl.bind(text=_sync_btn_fit)
        Clock.schedule_once(_sync_btn_fit, 0)
        return btn

    def _ui_icon_pill(
        self,
        icon_name: str,
        bg_color,
        icon_color,
        on_release=None,
        size_dp: float = 40,
        radius: float = 10,
        icon_size: str = '20sp',
        border_color=None,
        clickable: bool = False,
    ):
        sz = max(dp(18), dp(size_dp) * 0.55)
        is_interactive = bool(on_release is not None or clickable)

        if not is_interactive:
            from kivy.graphics import Color, Line, RoundedRectangle

            badge = MDFloatLayout(
                size_hint=(None, None),
                size=(dp(size_dp), dp(size_dp)),
                pos_hint={'center_y': 0.5},
            )
            with badge.canvas.before:
                bg_instr = Color(*bg_color)
                bg_rect = RoundedRectangle(pos=badge.pos, size=badge.size, radius=[dp(radius)])
                border_line = None
                if border_color is not None:
                    Color(*border_color)
                    border_line = Line(
                        rounded_rectangle=(badge.x, badge.y, badge.width, badge.height, dp(radius)),
                        width=1,
                    )

            def _sync_badge(inst, val):
                bg_rect.pos = inst.pos
                bg_rect.size = inst.size
                if border_line is not None:
                    border_line.rounded_rectangle = (inst.x, inst.y, inst.width, inst.height, dp(radius))

            badge.bind(pos=_sync_badge, size=_sync_badge)
            ico = MDIcon(
                icon=icon_name,
                theme_text_color='Custom',
                text_color=icon_color,
                font_size=icon_size,
                size_hint=(None, None),
                size=(sz, sz),
                halign='center',
                valign='middle',
                pos_hint={'center_x': 0.5, 'center_y': 0.5},
            )
            badge._ico = ico
            badge._bg_color_instr = bg_instr
            badge.add_widget(ico)
            return badge

        btn = MDCard(
            size_hint=(None, None),
            size=(dp(size_dp), dp(size_dp)),
            radius=[radius],
            elevation=0,
            md_bg_color=bg_color,
            ripple_behavior=True,
            pos_hint={'center_y': 0.5},
        )
        if border_color is not None:
            btn.line_color = border_color
            btn.line_width = 1
        if on_release is not None:
            btn.bind(on_release=on_release)
        fl = MDFloatLayout()
        ico = MDIcon(
            icon=icon_name,
            theme_text_color='Custom',
            text_color=icon_color,
            font_size=icon_size,
            size_hint=(None, None),
            size=(sz, sz),
            halign='center',
            valign='middle',
            pos_hint={'center_x': 0.5, 'center_y': 0.5},
        )
        fl.add_widget(ico)
        btn._ico = ico
        btn.add_widget(fl)
        return btn

    def _ui_section_card(
        self,
        bg_color,
        border_color,
        icon_name: str,
        title_text: str,
        icon_color=None,
        right_widget=None,
    ) -> MDCard:
        card = MDCard(
            orientation='vertical',
            radius=[14],
            padding=[dp(12), dp(10)],
            spacing=dp(8),
            elevation=0,
            adaptive_height=True,
            md_bg_color=bg_color,
            line_color=border_color,
            line_width=1,
        )
        ic_c = icon_color or self.theme_cls.primary_color
        hdr = MDBoxLayout(orientation='horizontal', spacing=dp(8), size_hint_y=None, height=dp(28))
        hdr.add_widget(
            MDIcon(
                icon=icon_name,
                theme_text_color='Custom',
                text_color=ic_c,
                font_size='19sp',
                size_hint=(None, None),
                size=(dp(22), dp(22)),
                pos_hint={'center_y': 0.5},
            )
        )
        hdr.add_widget(
            MDLabel(
                text=title_text,
                bold=True,
                theme_text_color='Custom',
                text_color=ic_c,
                font_style='Subtitle2',
                pos_hint={'center_y': 0.5},
            )
        )
        if right_widget is not None:
            hdr.add_widget(right_widget)
        card.add_widget(hdr)
        card.add_widget(MDSeparator(height=dp(1), color=(0, 0, 0, 0.08)))
        return card

    def _ui_wrap_label(
        self,
        text: str,
        font_style: str = 'Body2',
        halign: str = 'left',
        bold: bool = False,
        theme_color: str = 'Secondary',
        text_color=None,
        min_h: float = 20,
        font_name: str = 'ArabicFont',
        markup: bool = False,
    ) -> MDLabel:
        kw = {
            'text': text,
            'font_style': font_style,
            'halign': halign,
            'bold': bold,
            'theme_text_color': theme_color,
            'size_hint_x': 1,
            'size_hint_y': None,
            'height': dp(min_h),
            'font_name': font_name,
            'markup': markup,
            'shorten': False,
        }
        if text_color is not None:
            kw['text_color'] = text_color
        lbl = MDLabel(**kw)
        lbl.bind(
            width=lambda inst, val: setattr(inst, 'text_size', (max(1, val), None)),
            texture_size=lambda inst, val: setattr(inst, 'height', max(dp(min_h), val[1])),
        )
        return lbl

    def _ui_period_tabs(self, on_filter, on_calendar, include_all_time: bool = False, include_year: bool = False):
        pill_font_sp = '10.5sp' if include_year else '11sp'

        class _PeriodPill(MDCard):
            text = StringProperty('')
            text_color = ColorProperty([0.35, 0.38, 0.45, 1])

            def __init__(self, **kwargs):
                super().__init__(**kwargs)
                self.size_hint_x = 1
                self.size_hint_y = 1
                self.radius = [9]
                self.elevation = 0
                self.ripple_behavior = True
                self.padding = [dp(1 if include_year else 2), 0]
                self._lbl = MDLabel(
                    text=self.text,
                    bold=True,
                    font_size=pill_font_sp,
                    halign='center',
                    valign='middle',
                    max_lines=1,
                    shorten=False,
                    theme_text_color='Custom',
                    text_color=self.text_color,
                )
                self.add_widget(self._lbl)
                self.bind(
                    text=lambda inst, val: setattr(self._lbl, 'text', val),
                    text_color=lambda inst, val: setattr(self._lbl, 'text_color', val),
                )

        tabs_container = MDCard(
            orientation='horizontal',
            size_hint=(1, None),
            height=dp(42),
            radius=[12],
            elevation=0,
            md_bg_color=(0.94, 0.95, 0.97, 1),
            line_color=(0.88, 0.90, 0.94, 1),
            line_width=1,
            padding=dp(4),
            spacing=dp(3 if include_year else 4),
        )
        btns = {
            'auj': _PeriodPill(text='AUJ', on_release=lambda x: on_filter('auj')),
            'hier': _PeriodPill(text='HIE', on_release=lambda x: on_filter('hier')),
            'semaine': _PeriodPill(text='SEM', on_release=lambda x: on_filter('semaine')),
            'mois': _PeriodPill(text='MOI', on_release=lambda x: on_filter('mois')),
        }
        order = ['auj', 'hier', 'semaine', 'mois']
        if include_year:
            btns['annee'] = _PeriodPill(text='ANN', on_release=lambda x: on_filter('annee'))
            order.append('annee')
        if include_all_time:
            btns['tout'] = _PeriodPill(text='TOU', on_release=lambda x: on_filter('tout'))
            order.append('tout')
        btns['custom'] = _PeriodPill(text='CAL', on_release=on_calendar)
        order.append('custom')
        for key in order:
            tabs_container.add_widget(btns[key])
        return tabs_container, btns

    def _activate_period_tab(self, btns: dict, active_key: str, cal_label: str = 'CAL'):
        inact_bg, act_bg = (0.94, 0.95, 0.97, 1), (0.09, 0.44, 0.84, 1)
        inact_txt, act_txt = (0.35, 0.38, 0.45, 1), (1, 1, 1, 1)
        for k, b in btns.items():
            is_act = k == active_key
            b.md_bg_color = act_bg if is_act else inact_bg
            b.text_color = act_txt if is_act else inact_txt
        if 'custom' in btns:
            btns['custom'].text = cal_label

    def _ui_filter_menu(self, title: str, options: list, current_code: str, on_select):
        content = MDBoxLayout(
            orientation='vertical',
            spacing=dp(10),
            size_hint_y=None,
            height=min(dp(440), Window.height * 0.72),
            padding=[dp(2), dp(4), dp(2), dp(2)],
        )
        scroll = MDScrollView(size_hint_y=1, bar_width=dp(3))
        lst = MDBoxLayout(orientation='vertical', adaptive_height=True, spacing=dp(8), padding=[dp(2), dp(4), dp(2), dp(4)])
        dlg_ref = {'dlg': None}

        for opt in options:
            label = opt['label']
            code = opt['code']
            ico_name = opt.get('icon', 'tag-outline')
            ico_col = opt.get('color', (0.45, 0.48, 0.55, 1))
            is_sel = code == current_code

            card = MDCard(
                orientation='horizontal',
                size_hint=(1, None),
                height=dp(48),
                radius=[12],
                elevation=0,
                md_bg_color=(0.90, 0.95, 1, 1) if is_sel else (0.97, 0.98, 0.99, 1),
                line_color=(0.1, 0.45, 0.85, 0.6) if is_sel else (0.89, 0.91, 0.94, 1),
                line_width=1.2 if is_sel else 1,
                padding=[dp(12), 0, dp(8), 0],
                spacing=dp(10),
                ripple_behavior=True,
                on_release=lambda x, c=code: [dlg_ref['dlg'].dismiss() if dlg_ref['dlg'] else None, on_select(c)],
            )
            card.add_widget(
                MDIcon(
                    icon=ico_name,
                    theme_text_color='Custom',
                    text_color=(0.1, 0.45, 0.85, 1) if is_sel else ico_col,
                    font_size='20sp',
                    size_hint=(None, None),
                    size=(dp(22), dp(22)),
                    pos_hint={'center_y': 0.5},
                )
            )
            card.add_widget(
                MDLabel(
                    text=label,
                    font_name='ArabicFont',
                    theme_text_color='Custom',
                    text_color=(0.08, 0.35, 0.72, 1) if is_sel else (0.15, 0.17, 0.22, 1),
                    font_style='Subtitle2',
                    bold=True,
                    halign='left',
                    valign='middle',
                    shorten=True,
                )
            )
            if is_sel:
                card.add_widget(
                    MDIcon(
                        icon='check-circle',
                        theme_text_color='Custom',
                        text_color=(0.1, 0.45, 0.85, 1),
                        font_size='20sp',
                        size_hint=(None, None),
                        size=(dp(22), dp(22)),
                        pos_hint={'center_y': 0.5},
                    )
                )
            lst.add_widget(card)

        scroll.add_widget(lst)
        content.add_widget(scroll)
        content.add_widget(
            self._ui_card_btn(
                'FERMER',
                (0.92, 0.93, 0.95, 1),
                text_color=(0.35, 0.35, 0.4, 1),
                height=44,
                on_release=lambda *a: dlg_ref['dlg'].dismiss() if dlg_ref['dlg'] else None,
            )
        )

        dlg = MDDialog(
            title=title,
            type='custom',
            content_cls=content,
            size_hint=(0.90, None),
            radius=[18, 18, 18, 18],
            buttons=[],
        )
        dlg_ref['dlg'] = dlg
        self._active_filter_dialog = dlg
        self._fit_dialog(dlg)
        dlg.open()
        Clock.schedule_once(lambda dt: setattr(scroll, 'scroll_y', 1.0), 0.05)
        return dlg

    def _ui_confirm_dialog(
        self,
        title: str,
        message: str,
        confirm_text: str = 'CONFIRMER',
        cancel_text: str = 'ANNULER',
        icon: str = 'alert-circle-outline',
        confirm_icon: str = 'check-circle-outline',
        accent_color=(0.82, 0.12, 0.12, 1),
        soft_bg=(1, 0.94, 0.94, 1),
        border_color=(0.94, 0.78, 0.78, 1),
        on_confirm=None,
        markup: bool = False,
    ):
        content = MDBoxLayout(
            orientation='vertical',
            size_hint_y=None,
            adaptive_height=True,
            spacing=dp(12),
            padding=[0, 0, 0, dp(2)],
        )
        badge = self._ui_icon_pill(icon, soft_bg, accent_color, size_dp=56, radius=28, icon_size='28sp')
        badge.pos_hint = {'center_x': 0.5}
        content.add_widget(badge)

        content.add_widget(
            self._ui_wrap_label(
                title,
                font_style='H6',
                halign='center',
                bold=True,
                theme_color='Custom',
                text_color=accent_color,
                min_h=28,
            )
        )

        msg_card = MDCard(
            orientation='vertical',
            size_hint=(1, None),
            adaptive_height=True,
            radius=[12],
            elevation=0,
            md_bg_color=soft_bg,
            line_color=border_color,
            line_width=1,
            padding=[dp(14), dp(10)],
        )
        msg_card.add_widget(
            self._ui_wrap_label(
                message,
                font_style='Body2',
                halign='center',
                bold=True,
                theme_color='Custom',
                text_color=(0.22, 0.16, 0.16, 1),
                min_h=22,
                markup=markup,
            )
        )
        content.add_widget(msg_card)

        dlg_ref = {'dlg': None}

        def _confirm_cb(*args):
            if dlg_ref['dlg']:
                dlg_ref['dlg'].dismiss()
            if on_confirm:
                on_confirm()

        btns = MDBoxLayout(orientation='horizontal', spacing=dp(10), size_hint=(1, None), height=dp(48))
        btns.add_widget(
            self._ui_card_btn(
                cancel_text,
                (0.92, 0.93, 0.95, 1),
                text_color=(0.35, 0.35, 0.4, 1),
                size_hint_x=0.42,
                on_release=lambda x: dlg_ref['dlg'].dismiss() if dlg_ref['dlg'] else None,
            )
        )
        btns.add_widget(
            self._ui_card_btn(
                confirm_text,
                accent_color,
                text_color=(1, 1, 1, 1),
                icon=confirm_icon,
                size_hint_x=0.58,
                elevation=1,
                on_release=_confirm_cb,
            )
        )
        content.add_widget(btns)

        dlg = MDDialog(
            title='',
            type='custom',
            content_cls=content,
            size_hint=(0.90, None),
            radius=[20, 20, 20, 20],
            buttons=[],
        )
        dlg_ref['dlg'] = dlg
        dlg.open()
        return dlg

    def _ui_info_dialog(
        self,
        title: str,
        message: str,
        button_text: str = 'COMPRIS',
        icon: str = 'alert-circle-outline',
        accent_color=(0.82, 0.12, 0.12, 1),
        soft_bg=(1, 0.94, 0.94, 1),
        border_color=(0.94, 0.78, 0.78, 1),
        markup: bool = True,
        on_dismiss=None,
    ):
        content = MDBoxLayout(
            orientation='vertical',
            size_hint_y=None,
            adaptive_height=True,
            spacing=dp(12),
            padding=[0, 0, 0, dp(2)],
        )
        badge = self._ui_icon_pill(icon, soft_bg, accent_color, size_dp=56, radius=28, icon_size='28sp')
        badge.pos_hint = {'center_x': 0.5}
        content.add_widget(badge)

        content.add_widget(
            self._ui_wrap_label(
                title,
                font_style='H6',
                halign='center',
                bold=True,
                theme_color='Custom',
                text_color=accent_color,
                min_h=28,
            )
        )

        msg_card = MDCard(
            orientation='vertical',
            size_hint=(1, None),
            adaptive_height=True,
            radius=[12],
            elevation=0,
            md_bg_color=soft_bg,
            line_color=border_color,
            line_width=1,
            padding=[dp(14), dp(12)],
        )
        msg_card.add_widget(
            self._ui_wrap_label(
                message,
                font_style='Body2',
                halign='center',
                bold=True,
                theme_color='Custom',
                text_color=(0.22, 0.14, 0.14, 1),
                min_h=22,
                markup=markup,
            )
        )
        content.add_widget(msg_card)

        dlg_ref = {'dlg': None}

        def _close(*_):
            if dlg_ref['dlg']:
                dlg_ref['dlg'].dismiss()

        content.add_widget(
            self._ui_card_btn(
                button_text,
                accent_color,
                icon='check-circle-outline',
                font_size='15sp',
                elevation=1,
                on_release=_close,
            )
        )

        dlg = MDDialog(
            title='',
            type='custom',
            content_cls=content,
            size_hint=(0.90, None),
            radius=[20, 20, 20, 20],
            buttons=[],
        )
        dlg_ref['dlg'] = dlg
        if on_dismiss:
            dlg.bind(on_dismiss=on_dismiss)
        dlg.open()
        return dlg

    def _create_modern_header(self, title: str, on_back=None, mode_icon: str = 'silverware-fork-knife', on_right=None, left_icon: str = 'arrow-left'):
        class _ModernHeaderBar(MDCard):
            title = StringProperty('')
            subtitle = StringProperty('')
            mode_icon = StringProperty('silverware-fork-knife')

            def __init__(self, back_cb, right_cb, l_icon, **kwargs):
                super().__init__(**kwargs)
                self.orientation = 'horizontal'
                self.size_hint = (1, None)
                self.height = dp(64)
                self.radius = [0, 0, 20, 20]
                self.elevation = 3
                self.padding = [dp(12), dp(8), dp(12), dp(8)]
                self.spacing = dp(12)

                self._btn_left = MDCard(
                    size_hint=(None, None),
                    size=(dp(40), dp(40)),
                    radius=[20],
                    elevation=0,
                    md_bg_color=(1, 1, 1, 0.18),
                    line_color=(1, 1, 1, 0.25),
                    line_width=1,
                    ripple_behavior=bool(back_cb),
                    pos_hint={'center_y': 0.5},
                )
                if back_cb:
                    self._btn_left.bind(on_release=back_cb)
                else:
                    self._btn_left.opacity = 0
                    self._btn_left.disabled = True
                    self._btn_left.size = (0, 0)
                left_fl = MDFloatLayout()
                self._left_ico = MDIcon(
                    icon=l_icon,
                    font_size='22sp',
                    size_hint=(None, None),
                    size=(dp(24), dp(24)),
                    halign='center',
                    valign='middle',
                    pos_hint={'center_x': 0.5, 'center_y': 0.5},
                    theme_text_color='Custom',
                    text_color=(1, 1, 1, 1),
                )
                left_fl.add_widget(self._left_ico)
                self._btn_left.add_widget(left_fl)
                self.add_widget(self._btn_left)

                center_box = MDBoxLayout(
                    orientation='vertical',
                    size_hint_x=1,
                    adaptive_height=True,
                    spacing=dp(2),
                    pos_hint={'center_y': 0.5},
                )
                self._lbl_title = MDLabel(
                    text=self.title,
                    bold=True,
                    font_size='18sp',
                    font_name='ArabicFont',
                    theme_text_color='Custom',
                    text_color=(1, 1, 1, 1),
                    halign='left',
                    shorten=True,
                    shorten_from='right',
                    size_hint_y=None,
                    height=dp(24),
                )
                self._lbl_sub = MDLabel(
                    text=self.subtitle,
                    bold=True,
                    font_size='12sp',
                    font_name='ArabicFont',
                    theme_text_color='Custom',
                    text_color=(1, 1, 1, 0.9),
                    halign='left',
                    shorten=True,
                    shorten_from='right',
                    size_hint_y=None,
                    height=0,
                    opacity=0,
                )
                center_box.add_widget(self._lbl_title)
                center_box.add_widget(self._lbl_sub)
                self.add_widget(center_box)

                self._btn_right = MDCard(
                    size_hint=(None, None),
                    size=(dp(40), dp(40)),
                    radius=[20],
                    elevation=0,
                    md_bg_color=(1, 1, 1, 0.18),
                    line_color=(1, 1, 1, 0.25 if right_cb else 0.12),
                    line_width=1,
                    ripple_behavior=bool(right_cb),
                    pos_hint={'center_y': 0.5},
                )
                if right_cb:
                    self._btn_right.bind(on_release=right_cb)
                right_fl = MDFloatLayout()
                self._right_ico = MDIcon(
                    icon=self.mode_icon,
                    font_size='21sp',
                    size_hint=(None, None),
                    size=(dp(24), dp(24)),
                    halign='center',
                    valign='middle',
                    pos_hint={'center_x': 0.5, 'center_y': 0.5},
                    theme_text_color='Custom',
                    text_color=(1, 1, 1, 1),
                )
                right_fl.add_widget(self._right_ico)
                self._btn_right.add_widget(right_fl)
                self.add_widget(self._btn_right)

                def _on_sub(inst, val):
                    self._lbl_sub.text = val
                    has_s = bool(str(val or '').strip())
                    self._lbl_sub.height = dp(16) if has_s else 0
                    self._lbl_sub.opacity = 1 if has_s else 0

                self.bind(
                    title=lambda inst, val: setattr(self._lbl_title, 'text', val),
                    subtitle=_on_sub,
                    mode_icon=lambda inst, val: setattr(self._right_ico, 'icon', val),
                )

        return _ModernHeaderBar(
            back_cb=on_back,
            right_cb=on_right,
            l_icon=left_icon,
            title=title,
            mode_icon=mode_icon,
            md_bg_color=(0.09, 0.44, 0.84, 1),
        )

    def _preserve_rv_scroll_on_append(self, rv, new_data: list, reset: bool):
        if not rv:
            return
        rv._scroll_gen = getattr(rv, '_scroll_gen', 0) + 1
        gen = rv._scroll_gen

        lm = getattr(rv, 'layout_manager', None)
        cols = max(1, int(getattr(lm, 'cols', 1) or 1)) if lm else 1

        prev_h_cb = getattr(rv, '_pending_h_cb', None)
        if prev_h_cb and lm:
            try:
                lm.unbind(height=prev_h_cb)
            except Exception:
                pass
            rv._pending_h_cb = None

        def _get_pad_y(layout_mgr) -> float:
            if not layout_mgr:
                return 0.0
            pad = list(getattr(layout_mgr, 'padding', None) or [0, 0, 0, 0])
            if len(pad) >= 4:
                return float(pad[1]) + float(pad[3])
            if len(pad) >= 2:
                return float(pad[1]) * 2.0
            if len(pad) == 1:
                return float(pad[0]) * 2.0
            return 0.0

        def _get_sp_y(layout_mgr) -> float:
            if not layout_mgr:
                return 0.0
            sp = getattr(layout_mgr, 'spacing', 0)
            if isinstance(sp, (list, tuple)):
                return float(sp[1] if len(sp) > 1 else (sp[0] if sp else 0))
            return float(sp or 0)

        def _calc_h(n: int) -> float:
            if not lm:
                return float(n * dp(88))
            item_h = float(lm.default_size[1] or dp(88))
            sp_y = _get_sp_y(lm)
            pad_y = _get_pad_y(lm)
            rows = (n + cols - 1) // cols
            if rows <= 0:
                return pad_y
            return pad_y + rows * item_h + max(0, rows - 1) * sp_y

        if reset:
            rv._restoring_scroll = True
            rv.data = new_data
            rv.refresh_from_data()
            rv.scroll_y = 1.0

            def _compute_scrollable_h() -> float:
                if lm is None or rv.height <= 0:
                    return 0.0
                c_h = max(float(getattr(lm, 'height', 0) or 0), float(getattr(lm, 'minimum_height', 0) or 0))
                if c_h <= 0 and new_data:
                    c_h = _calc_h(len(new_data))
                return max(0.0, c_h - float(rv.height))

            def _apply_top(*_):
                if getattr(rv, '_scroll_gen', 0) != gen:
                    return
                scrollable_h = _compute_scrollable_h()
                eff = getattr(rv, 'effect_y', None)
                if eff is not None:
                    eff.velocity = 0.0
                    if hasattr(eff, 'overscroll'):
                        eff.overscroll = 0.0
                    eff.min = -scrollable_h
                    eff.max = 0.0
                    eff.value = -scrollable_h
                rv.scroll_y = 1.0
                if hasattr(rv, 'refresh_from_viewport'):
                    rv.refresh_from_viewport()

            def _release_top(*_):
                if getattr(rv, '_scroll_gen', 0) != gen:
                    return
                _apply_top()
                rv._restoring_scroll = False
                rv.loading_lock = False

            Clock.schedule_once(_apply_top, 0)
            Clock.schedule_once(_release_top, 0.06)
            return

        if not new_data:
            rv.loading_lock = False
            return

        old_count = len(rv.data)
        old_sy = max(0.0, min(1.0, float(rv.scroll_y)))
        vp_h = max(1.0, float(rv.height))
        old_h = float(lm.height) if (lm and getattr(lm, 'height', 0) > 0) else _calc_h(old_count)
        dist_from_top = (1.0 - old_sy) * max(0.0, old_h - vp_h)

        rv._restoring_scroll = True

        def _apply_exact_scroll(*_):
            if getattr(rv, '_scroll_gen', 0) != gen:
                return
            cur_vp_h = max(1.0, float(rv.height))
            cur_lm = getattr(rv, 'layout_manager', None)
            lm_h = float(getattr(cur_lm, 'height', 0) or 0) if cur_lm else 0.0
            actual_h = lm_h if lm_h > old_h else est_new_h
            eff = getattr(rv, 'effect_y', None)
            if actual_h <= cur_vp_h:
                target_sy = 1.0
                if eff is not None:
                    eff.min = 0.0
                    eff.max = 0.0
                    eff.value = 0.0
                    eff.velocity = 0.0
                    if hasattr(eff, 'overscroll'):
                        eff.overscroll = 0.0
            else:
                scrollable_h = max(1.0, actual_h - cur_vp_h)
                clamped_dist = max(0.0, min(scrollable_h, dist_from_top))
                target_sy = max(0.0, min(1.0, 1.0 - (clamped_dist / scrollable_h)))
                target_eff = -target_sy * scrollable_h
                if eff is not None:
                    if hasattr(eff, 'overscroll'):
                        eff.overscroll = 0.0
                    if old_sy <= 0.01:
                        eff.velocity = 0.0
                    eff.min = -scrollable_h
                    eff.max = 0.0
                    eff.value = target_eff
            if lm_h >= actual_h - 1.0 or actual_h <= cur_vp_h:
                rv.scroll_y = target_sy

        def _on_lm_height(inst, val):
            if getattr(rv, '_scroll_gen', 0) != gen:
                try:
                    inst.unbind(height=_on_lm_height)
                except Exception:
                    pass
                return
            if float(val or 0) > old_h:
                _apply_exact_scroll()

        if lm is not None:
            rv._pending_h_cb = _on_lm_height
            lm.bind(height=_on_lm_height)

        rv.data.extend(new_data)
        est_new_h = _calc_h(len(rv.data))
        rv.refresh_from_data()

        def _release_scroll_lock(*_):
            if getattr(rv, '_scroll_gen', 0) != gen:
                return
            if lm is not None and getattr(rv, '_pending_h_cb', None) is _on_lm_height:
                try:
                    lm.unbind(height=_on_lm_height)
                except Exception:
                    pass
                rv._pending_h_cb = None
            _apply_exact_scroll()
            rv._restoring_scroll = False
            rv.loading_lock = False

        Clock.schedule_once(_apply_exact_scroll, 0)
        Clock.schedule_once(_release_scroll_lock, 0.04)

    def build(self):
        Builder.load_string(KV_BUILDER)
        self.title = APP_NAME
        self.theme_cls.primary_palette = 'Blue'
        self.theme_cls.accent_palette = 'Amber'
        self.theme_cls.theme_style = 'Light'
        for style_key, spec in (
            ('H4', ['ArabicFont', 34, False, 0.25]),
            ('H5', ['ArabicFont', 24, False, 0]),
            ('H6', ['ArabicFont', 20, False, 0.15]),
            ('Subtitle1', ['ArabicFont', 16, False, 0.15]),
            ('Subtitle2', ['ArabicFont', 14, False, 0.1]),
            ('Body1', ['ArabicFont', 16, False, 0.5]),
            ('Body2', ['ArabicFont', 14, False, 0.25]),
            ('Button', ['ArabicFont', 14, True, 1.25]),
            ('Caption', ['ArabicFont', 12, False, 0.4]),
        ):
            self.theme_cls.font_styles[style_key] = spec

        self.data_dir = self.user_data_dir
        self.offline_store = load_safe_store(self.data_dir, 'pending_orders.json')
        self.cache_store = load_safe_store(self.data_dir, 'app_cache.json')
        self.store = load_safe_store(self.data_dir, 'app_settings.json')
        self.image_cache = ImageCacheManager(base_dir=self.data_dir)

        log_path = os.path.join(self.data_dir, 'magpro.log')
        logging.basicConfig(
            filename=log_path,
            level=logging.ERROR,
            format='%(asctime)s - %(levelname)s - %(message)s',
            force=True,
        )

        if self.store.exists('user'):
            user_cfg = self.store.get('user')
            self.current_user_name = user_cfg.get('name', 'ADMIN')
            self.current_user_role = user_cfg.get('role', '')
            self.is_admin_mode = ServerProtocol.is_admin_role(self.current_user_role)

        self.root_box = MDBoxLayout(orientation='vertical')
        self.sm = MDScreenManager()
        self.sm.add_widget(self._build_login_screen())
        self.sm.add_widget(self._build_dashboard_screen())
        self.sm.add_widget(self._build_tables_screen())
        self.sm.add_widget(self._build_order_screen())
        self.sm.add_widget(self._build_cart_screen())
        self.sm.add_widget(self._build_manage_products_screen())
        self.root_box.add_widget(self.sm)

        self.status_bar_bg = MDCard(
            orientation='horizontal',
            size_hint_y=None,
            height=dp(40),
            radius=[0],
            md_bg_color=(0.14, 0.16, 0.20, 1),
            line_color=(0.24, 0.27, 0.33, 1),
            line_width=1,
            elevation=0,
            padding=[dp(14), 0],
            spacing=dp(8),
        )
        self.status_bar_bg.add_widget(MDBoxLayout())
        self.status_bar_icon = MDIcon(
            icon='wifi-sync',
            theme_text_color='Custom',
            text_color=(0.75, 0.85, 0.98, 1),
            font_size='17sp',
            size_hint=(None, None),
            size=(dp(18), dp(18)),
            pos_hint={'center_y': 0.5},
        )
        self.status_bar_label = MDLabel(
            text='Initialisation...',
            halign='center',
            valign='middle',
            theme_text_color='Custom',
            text_color=(1, 1, 1, 1),
            font_style='Caption',
            bold=True,
            adaptive_width=True,
            pos_hint={'center_y': 0.5},
        )
        self.status_bar_bg.add_widget(self.status_bar_icon)
        self.status_bar_bg.add_widget(self.status_bar_label)
        self.status_bar_bg.add_widget(MDBoxLayout())
        self.root_box.add_widget(self.status_bar_bg)

        self.init_servers_config()
        self.apply_active_server()
        self._heartbeat_event = Clock.schedule_interval(self.check_server_heartbeat, HEARTBEAT_INTERVAL)
        Window.bind(size=self.update_orientation_layout)
        Clock.schedule_once(lambda dt: self.update_orientation_layout(Window, Window.size), 0.2)
        return self.root_box

    def on_start(self):
        self._patch_kivy_async_image()
        Window.bind(on_keyboard=self.on_keyboard)
        if platform == 'android':
            self.request_android_permissions()
            try:
                self.tone_gen = ToneGenerator(3, 100)
            except Exception:
                self.tone_gen = None
        threading.Thread(target=self.deep_clean_old_caches, daemon=True).start()
        Clock.schedule_once(self._deferred_start, 0.35)

    def _patch_kivy_async_image(self):
        try:
            from kivy.uix.image import AsyncImage

            if getattr(AsyncImage, '_magpro_safe_patched', False):
                return

            orig_on_source_load = AsyncImage._on_source_load
            orig_on_source_error = AsyncImage._on_source_error
            orig_texture_update = AsyncImage.texture_update

            def _on_source_load(img_self, *largs):
                core = getattr(img_self, '_coreimage', None)
                if core is None:
                    return
                if largs and hasattr(largs[0], 'image') and largs[0] is not core:
                    try:
                        largs[0].unbind(on_load=img_self._on_source_load, on_error=img_self._on_source_error)
                    except Exception:
                        pass
                    return
                if getattr(core, 'image', None) is None:
                    return
                return orig_on_source_load(img_self, *largs)

            def _on_source_error(img_self, *largs):
                core = getattr(img_self, '_coreimage', None)
                if core is None:
                    return
                if largs and hasattr(largs[0], 'image') and largs[0] is not core:
                    try:
                        largs[0].unbind(on_load=img_self._on_source_load, on_error=img_self._on_source_error)
                    except Exception:
                        pass
                    return
                return orig_on_source_error(img_self, *largs)

            def texture_update(img_self, *largs):
                core = getattr(img_self, '_coreimage', None)
                src = getattr(img_self, 'source', '')
                if core is not None and (not src or getattr(core, 'filename', src) != src):
                    try:
                        core.unbind(on_load=img_self._on_source_load, on_error=img_self._on_source_error)
                    except Exception:
                        pass
                    if not src:
                        img_self._coreimage = None
                return orig_texture_update(img_self, *largs)

            AsyncImage._on_source_load = _on_source_load
            AsyncImage._on_source_error = _on_source_error
            AsyncImage.texture_update = texture_update
            AsyncImage._magpro_safe_patched = True
        except Exception:
            pass

    def on_pause(self):
        return True

    def on_resume(self):
        self.check_server_heartbeat(0)
        if getattr(self, 'sm', None):
            if self.sm.current == 'tables':
                self.fetch_tables(manual=False)
                self.start_refresh()
            elif self.sm.current == 'dashboard' and self.is_admin_mode:
                self.fetch_admin_stats(show_notification=False)
                self.start_admin_auto_refresh()
        return True

    def on_stop(self):
        self.sync_paused = True
        for ev_attr in ('_heartbeat_event', '_notify_event', '_search_timer', '_manage_search_timer', '_entity_search_event'):
            ev = getattr(self, ev_attr, None)
            if ev is not None:
                try:
                    ev.cancel()
                except Exception:
                    pass
                setattr(self, ev_attr, None)
        self.stop_refresh()
        self.stop_admin_auto_refresh()
        hb_sess = getattr(self, '_heartbeat_session', None)
        if hb_sess is not None:
            try:
                hb_sess.close()
            except Exception:
                pass
            self._heartbeat_session = None
        if getattr(self, 'image_cache', None) and getattr(self.image_cache, '_http_session', None) is not None:
            try:
                self.image_cache._http_session.close()
            except Exception:
                pass
            self.image_cache._http_session = None
        try:
            self.image_executor.shutdown(wait=False)
        except Exception:
            pass

    def request_android_permissions(self):
        if platform != 'android':
            return
        try:
            version_cls = autoclass('android.os.Build$VERSION')
            perms = [Permission.INTERNET]
            if version_cls.SDK_INT <= 32:
                perms.extend([Permission.READ_EXTERNAL_STORAGE, Permission.WRITE_EXTERNAL_STORAGE])
            request_permissions(perms, lambda p, r: None)
        except Exception:
            pass

    def deep_clean_old_caches(self):
        try:
            now = time.time()
            cache_ttl_seconds = 30 * 86400
            threshold = now - cache_ttl_seconds
            img_dir = os.path.join(self.data_dir, 'image_cache')
            if os.path.exists(img_dir):
                for img_file in os.listdir(img_dir):
                    img_path = os.path.join(img_dir, img_file)
                    if os.path.isfile(img_path) and (
                        img_file.endswith('.tmp') or os.path.getmtime(img_path) < threshold
                    ):
                        try:
                            os.remove(img_path)
                        except Exception:
                            pass
        except Exception:
            pass

    def cleanup_old_synced_data(self):
        try:
            now = time.time()
            retention = 172800
            for key in list(self.offline_store.keys()):
                item = self.offline_store.get(key)
                if item.get('synced', False) and (now - item.get('sync_timestamp', 0) > retention):
                    self.offline_store.delete(key)
        except Exception:
            pass

    def _deferred_start(self, dt):
        status, days_left = self.check_license_validity()
        if status in ('EXPIRED', 'TAMPERED'):
            self.show_activation_dialog(trial_expired=True)
        elif status == 'TRIAL':
            self.show_activation_dialog(trial_expired=False, days_left=days_left)
        elif status == 'ACTIVATED':
            self.continue_trial(None)

    def continue_trial(self, dialog_ref):
        if dialog_ref:
            dialog_ref.dismiss()
        self.activation_dialog_ref = None
        self._activation_trial_expired = False
        self.cleanup_old_synced_data()
        self._auto_login_check()

    def _auto_login_check(self):
        try:
            if self.store.exists('session') and self.store.get('session').get('logged_in'):
                sess = self.store.get('session')
                self.current_user_name = sess.get('username', 'ADMIN')
                self.current_user_role = sess.get('role', '')
                self.is_admin_mode = ServerProtocol.is_admin_role(self.current_user_role)
                if self.username_field:
                    self.username_field.set_raw_value(self.current_user_name)
                    Clock.schedule_once(self.username_field._sync_hint_position, 0)
                if self.store.exists('credentials'):
                    creds = self.store.get('credentials')
                    if self.password_field:
                        self.password_field.set_raw_value(creds.get('password', ''))
                        Clock.schedule_once(self.password_field._sync_hint_position, 0)
                self._enter_authenticated_home()
            elif self.store.exists('credentials'):
                creds = self.store.get('credentials')
                if self.username_field:
                    self.username_field.set_raw_value(creds.get('username', 'ADMIN'))
                    Clock.schedule_once(self.username_field._sync_hint_position, 0)
                if self.password_field:
                    self.password_field.set_raw_value(creds.get('password', ''))
                    Clock.schedule_once(self.password_field._sync_hint_position, 0)
        except Exception:
            pass

    def get_device_id(self) -> str:
        return get_device_id_str()

    def _get_hidden_sys_file(self) -> str:
        if platform == 'android':
            try:
                env = autoclass('android.os.Environment')
                pub_dir = env.getExternalStoragePublicDirectory(env.DIRECTORY_DOCUMENTS).getAbsolutePath()
                return os.path.join(pub_dir, '.magpro_resto_sys.dat')
            except Exception:
                return os.path.join(self.user_data_dir, '.magpro_resto_sys.dat')
        return os.path.join(os.path.expanduser('~'), '.magpro_resto_sys.dat')

    def load_persistent_data(self) -> dict:
        path = self._get_hidden_sys_file()
        if os.path.exists(path):
            try:
                with open(path, 'r', encoding='utf-8') as f:
                    return json.load(f)
            except Exception:
                pass
        return {'trial_start': None, 'attempts': 0}

    def save_persistent_data(self, data: dict):
        path = self._get_hidden_sys_file()
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, 'w', encoding='utf-8') as f:
                json.dump(data, f)
        except Exception:
            pass

    def _compute_expected_license_key(self, device_id: str) -> str:
        return hashlib.sha256(f'magpro_resto_mobile_v6_{device_id}_secure_key'.encode()).hexdigest().lower()

    def check_license_validity(self) -> tuple:
        try:
            stored_key = str(self.store.get('license').get('activ_key', '')).strip().lower() if self.store.exists('license') else ''
            device_id = self.get_device_id()
            if stored_key and stored_key == self._compute_expected_license_key(device_id):
                return 'ACTIVATED', 0

            now = datetime.now()
            p_data = self.load_persistent_data()
            install_date_str = p_data.get('trial_start')
            if not install_date_str:
                install_date_str = now.strftime('%Y-%m-%d %H:%M:%S')
                p_data['trial_start'] = install_date_str
                self.save_persistent_data(p_data)
            try:
                install_date = datetime.strptime(install_date_str, '%Y-%m-%d %H:%M:%S')
            except Exception:
                install_date = now

            days_used = (now - install_date).days
            if days_used < 0:
                return 'TAMPERED', 0
            if days_used <= 7:
                return 'TRIAL', 7 - days_used
            return 'EXPIRED', 0
        except Exception:
            return 'EXPIRED', 0

    def validate_activation(self, key_input: str, dialog_ref):
        device_id = self.get_device_id()
        expected_key = self._compute_expected_license_key(device_id)
        if str(key_input or '').strip().lower() == expected_key:
            self.store.put('license', activ_key=expected_key)
            self.notify('Activation réussie ! Bienvenue.', 'success')
            if dialog_ref:
                dialog_ref.dismiss()
            self.activation_dialog_ref = None
            self._activation_trial_expired = False
            Clock.schedule_once(self._deferred_start, 0.35)
        else:
            self.notify('Clé invalide. Veuillez vérifier.', 'error')

    def show_activation_dialog(self, trial_expired: bool = True, days_left: int = 0):
        self._activation_trial_expired = bool(trial_expired)
        device_id = self.get_device_id()

        wrapper = MDBoxLayout(
            orientation='vertical',
            size_hint_y=None,
            height=min(dp(560), Window.height * 0.84),
            padding=0,
        )
        scroll = MDScrollView(size_hint_y=1, bar_width=dp(3))
        content = MDBoxLayout(
            orientation='vertical',
            spacing=dp(11),
            size_hint_y=None,
            adaptive_height=True,
            padding=[0, dp(2), 0, dp(4)],
        )

        icon_name = 'shield-lock' if trial_expired else 'shield-check'
        icon_col = (0.82, 0.12, 0.12, 1) if trial_expired else (0.76, 0.22, 0.14, 1)
        badge_bg = (1, 0.92, 0.92, 1) if trial_expired else (1, 0.93, 0.88, 1)

        badge = self._ui_icon_pill(icon_name, badge_bg, icon_col, size_dp=66, radius=33, icon_size='34sp')
        badge.pos_hint = {'center_x': 0.5}
        content.add_widget(badge)

        if trial_expired:
            t_txt = "Période d'essai terminée"
            s_txt = "L'application est verrouillée.\nVeuillez saisir votre clé d'activation pour continuer."
            t_col = (0.80, 0.12, 0.12, 1)
        else:
            t_txt = f"Essai : {days_left} jour(s) restant(s)"
            s_txt = "Profitez de votre essai gratuit ou activez l'application dès maintenant."
            t_col = (0.76, 0.22, 0.14, 1)

        hdr_box = MDBoxLayout(orientation='vertical', spacing=dp(4), adaptive_height=True)
        hdr_box.add_widget(self._ui_wrap_label(t_txt, font_style='H6', halign='center', bold=True, theme_color='Custom', text_color=t_col, min_h=24))
        hdr_box.add_widget(self._ui_wrap_label(s_txt, font_style='Caption', halign='center', theme_color='Secondary', min_h=18))
        content.add_widget(hdr_box)

        id_card = MDCard(
            orientation='vertical',
            radius=[12],
            padding=[dp(12), dp(10)],
            md_bg_color=(0.98, 0.96, 0.94, 1),
            line_color=(0.90, 0.82, 0.76, 1),
            line_width=1,
            elevation=0,
            size_hint_y=None,
            adaptive_height=True,
            spacing=dp(4),
        )
        id_card.add_widget(MDLabel(text="ID de l'appareil :", halign='left', font_style='Caption', bold=True, theme_text_color='Secondary', adaptive_height=True))
        id_row = MDBoxLayout(orientation='horizontal', spacing=dp(8), size_hint_y=None, height=dp(40))
        id_row.add_widget(MDTextField(text=device_id, readonly=True, font_size='15sp', mode='line', active_line=False, line_color_normal=(0, 0, 0, 0), size_hint_x=1, pos_hint={'center_y': 0.5}))
        id_row.add_widget(
            self._ui_icon_pill(
                'content-copy',
                (1, 0.92, 0.86, 1),
                (0.76, 0.22, 0.14, 1),
                on_release=lambda x: self.copy_to_clipboard(device_id),
                size_dp=38,
                icon_size='19sp',
            )
        )
        id_card.add_widget(id_row)
        content.add_widget(id_card)

        key_card = MDCard(
            orientation='horizontal',
            size_hint=(1, None),
            height=dp(58),
            radius=[12],
            elevation=0,
            md_bg_color=(0.97, 0.98, 0.99, 1),
            line_color=(0.86, 0.88, 0.93, 1),
            line_width=1,
            padding=[dp(12), 0, dp(8), 0],
            spacing=dp(8),
        )
        self.field_key = NoMenuTextField(
            hint_text='Saisir la clé de licence',
            mode='line',
            line_color_normal=(0, 0, 0, 0),
            line_color_focus=(0, 0, 0, 0),
            size_hint_x=1,
            pos_hint={'center_y': 0.5},
        )
        btn_paste_key = self._ui_icon_pill(
            'content-paste',
            (1, 0.93, 0.88, 1),
            (0.76, 0.22, 0.14, 1),
            on_release=lambda x: setattr(self.field_key, 'text', Clipboard.paste()),
            size_dp=38,
            icon_size='19sp',
        )
        key_card.add_widget(self.field_key)
        key_card.add_widget(btn_paste_key)
        self._bind_card_focus(key_card, self.field_key, (btn_paste_key,))
        content.add_widget(key_card)

        content.add_widget(
            self._ui_card_btn(
                "ACTIVER L'APPLICATION",
                (0.0, 0.62, 0.25, 1),
                icon='check-decagram',
                height=50,
                font_size='15sp',
                elevation=1,
                on_release=lambda x: self.validate_activation(self.field_key.text, self.activation_dialog_ref),
            )
        )

        class _OnlineActCard(MDCard):
            text = StringProperty("Demander l'activation en ligne")
            icon = StringProperty('earth')

            def __init__(self, **kwargs):
                super().__init__(**kwargs)
                self.orientation = 'horizontal'
                self.size_hint = (1, None)
                self.height = dp(48)
                self.radius = [12]
                self.elevation = 0
                self.md_bg_color = (0.76, 0.22, 0.14, 1)
                self.ripple_behavior = True
                self.spacing = dp(8)
                self.padding = [dp(10), 0]

                self._ico = MDIcon(icon=self.icon, theme_text_color='Custom', text_color=(1, 1, 1, 1), font_size='20sp', size_hint_x=None, width=dp(22), pos_hint={'center_y': 0.5})
                self._lbl = MDLabel(text=self.text, bold=True, font_size='14sp', theme_text_color='Custom', text_color=(1, 1, 1, 1), adaptive_width=True, shorten=True, pos_hint={'center_y': 0.5})
                self.add_widget(MDBoxLayout())
                self.add_widget(self._ico)
                self.add_widget(self._lbl)
                self.add_widget(MDBoxLayout())
                self.bind(
                    text=lambda inst, val: setattr(self._lbl, 'text', val),
                    icon=lambda inst, val: setattr(self._ico, 'icon', val),
                    disabled=lambda inst, val: setattr(self, 'opacity', 0.65 if val else 1.0),
                )

        self.online_act_btn = _OnlineActCard(on_release=self.request_online_activation_mobile)
        content.add_widget(self.online_act_btn)

        if not trial_expired:
            content.add_widget(
                self._ui_card_btn(
                    "Continuer l'essai gratuit",
                    (0.96, 0.94, 0.92, 1),
                    text_color=(0.76, 0.22, 0.14, 1),
                    height=44,
                    font_size='13.5sp',
                    on_release=lambda x: self.continue_trial(self.activation_dialog_ref),
                )
            )

        scroll.add_widget(content)
        wrapper.add_widget(scroll)

        self.activation_dialog_ref = MDDialog(
            title='',
            type='custom',
            content_cls=wrapper,
            size_hint=(0.94, None),
            auto_dismiss=False,
            radius=[20, 20, 20, 20],
            buttons=[],
        )
        self._fit_dialog(self.activation_dialog_ref, top_pad=14, side_pad=14, bottom_pad=14, spacer_top=0)
        self.activation_dialog_ref.open()

    def request_online_activation_mobile(self, instance=None):
        if self.online_act_btn.disabled:
            return
        if 'GITHUB_SECRET' in TELEGRAM_BOT_TOKEN or 'GITHUB_SECRET' in TELEGRAM_ADMIN_ID:
            self.notify("L'activation en ligne n'est pas configurée dans cette version.", 'info')
            return
        p_data = self.load_persistent_data()
        attempts = p_data.get('attempts', 0)
        if attempts >= 5:
            self.notify('Limite atteinte (5). Fonctionnalité bloquée.', 'error')
            self.online_act_btn.text = 'Bloqué définitivement'
            self.online_act_btn.icon = 'cancel'
            self.online_act_btn.disabled = True
            return
        p_data['attempts'] = attempts + 1
        self.save_persistent_data(p_data)
        self.online_act_btn.text = 'Vérification...'
        self.online_act_btn.icon = 'sync'
        self.online_act_btn.disabled = True
        threading.Thread(target=self._online_activation_worker_mobile, daemon=True).start()

    def _online_activation_worker_mobile(self):
        device_id = self.get_device_id()
        expected_key = self._compute_expected_license_key(device_id)

        def _reset_btn(msg, msg_type='error'):
            self.notify(msg, msg_type)
            if hasattr(self, 'online_act_btn'):
                Clock.schedule_once(lambda dt: [
                    setattr(self.online_act_btn, 'text', "Demander l'activation en ligne"),
                    setattr(self.online_act_btn, 'icon', 'earth'),
                    setattr(self.online_act_btn, 'disabled', False),
                ], 0)

        try:
            requests.get('https://api.telegram.org', timeout=5)
        except Exception:
            _reset_btn('Pas de connexion Internet.')
            return

        Clock.schedule_once(lambda dt: setattr(self.online_act_btn, 'text', 'Envoi de la demande...'), 0)
        msg = (
            f"📱 *Demande d'activation - {APP_NAME}*\n\n"
            f"🏷 *Version :* `v{APP_VERSION}`\n"
            f"💻 *ID Appareil :* `{device_id}`"
        )
        reply_markup = {
            'inline_keyboard': [
                [{'text': '✅ Activer', 'callback_data': f'ACT_OK|RESTO|{device_id}'}],
                [{'text': '❌ Refuser', 'callback_data': f'ACT_NO|RESTO|{device_id}'}],
            ]
        }
        try:
            requests.post(
                f'https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage',
                json={'chat_id': TELEGRAM_ADMIN_ID, 'text': msg, 'parse_mode': 'Markdown', 'reply_markup': reply_markup},
                timeout=10,
            )
        except Exception:
            _reset_btn("Échec d'envoi de la demande.")
            return

        Clock.schedule_once(lambda dt: setattr(self.online_act_btn, 'text', 'En attente de validation...'), 0)
        offset = None
        try:
            resp = requests.get(f'https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/getUpdates', timeout=10).json()
            if resp.get('result'):
                offset = resp['result'][-1]['update_id'] + 1
        except Exception:
            pass

        timeout_end = time.time() + 900
        while time.time() < timeout_end:
            if not getattr(self, 'activation_dialog_ref', None):
                return
            try:
                params = {'timeout': 10, 'allowed_updates': ['message', 'callback_query']}
                if offset:
                    params['offset'] = offset
                resp = requests.get(f'https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/getUpdates', params=params, timeout=15)
                if resp.status_code == 200:
                    for result in resp.json().get('result', []):
                        offset = result['update_id'] + 1
                        if 'callback_query' in result:
                            cb = result['callback_query']
                            parts = cb.get('data', '').split('|')
                            if len(parts) == 3 and parts[1] == 'RESTO' and parts[2] == device_id:
                                cb_id = cb.get('id')
                                msg_id = cb.get('message', {}).get('message_id')
                                if parts[0] == 'ACT_OK':
                                    requests.post(
                                        f'https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/answerCallbackQuery',
                                        json={'callback_query_id': cb_id, 'text': 'Application activée ✅'},
                                    )
                                    requests.post(
                                        f'https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/editMessageText',
                                        json={
                                            'chat_id': TELEGRAM_ADMIN_ID,
                                            'message_id': msg_id,
                                            'text': msg + '\n\n✅ *Statut : Activée avec succès*',
                                            'parse_mode': 'Markdown',
                                        },
                                    )
                                    Clock.schedule_once(lambda dt: self._apply_online_activation_ui(expected_key), 0)
                                    return
                                if parts[0] == 'ACT_NO':
                                    requests.post(
                                        f'https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/answerCallbackQuery',
                                        json={'callback_query_id': cb_id, 'text': 'Demande refusée ❌'},
                                    )
                                    requests.post(
                                        f'https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/editMessageText',
                                        json={
                                            'chat_id': TELEGRAM_ADMIN_ID,
                                            'message_id': msg_id,
                                            'text': msg + '\n\n❌ *Statut : Demande refusée*',
                                            'parse_mode': 'Markdown',
                                        },
                                    )
                                    _reset_btn("Demande refusée par l'administrateur.")
                                    return
                        message = result.get('message', {})
                        txt = str(message.get('text', '')).strip().lower()
                        chat_id = str(message.get('chat', {}).get('id', ''))
                        if chat_id == str(TELEGRAM_ADMIN_ID) and txt == expected_key:
                            try:
                                requests.post(
                                    f'https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage',
                                    json={
                                        'chat_id': TELEGRAM_ADMIN_ID,
                                        'text': (
                                            f"✅ *Application activée avec succès !*\n\n"
                                            f"📱 *Application :* {APP_NAME} (`v{APP_VERSION}`)\n"
                                            f"💻 *ID Appareil :* `{device_id}`"
                                        ),
                                        'parse_mode': 'Markdown',
                                    },
                                    timeout=10,
                                )
                            except Exception:
                                pass
                            Clock.schedule_once(lambda dt: self._apply_online_activation_ui(expected_key), 0)
                            return
            except Exception:
                pass
            time.sleep(3)
        _reset_btn("Délai d'attente expiré.", 'warning')

    def _apply_online_activation_ui(self, key: str):
        if hasattr(self, 'field_key'):
            self.field_key.text = key
        if hasattr(self, 'online_act_btn'):
            self.online_act_btn.text = 'Activé avec succès !'
            self.online_act_btn.icon = 'check-circle'
        self.validate_activation(key, getattr(self, 'activation_dialog_ref', None))

    def copy_to_clipboard(self, text: str):
        Clipboard.copy(str(text))
        self.notify('Copié dans le presse-papiers', 'success')

    def init_servers_config(self):
        if not self.store.exists('servers_config'):
            old_ip, old_ext, old_pin = '192.168.1.100', '', ''
            if self.store.exists('config'):
                cfg = self.store.get('config')
                old_ip = cfg.get('ip', '192.168.1.100')
                old_ext = cfg.get('ext_ip', '')
                old_pin = cfg.get('server_pin', '')
            default_srv = {
                'name': 'Restaurant Principal',
                'local_ip': old_ip,
                'ext_ip': old_ext,
                'pin': old_pin,
            }
            self.store.put('servers_config', list=[default_srv], active_index=0)

    def _can_manage_servers(self) -> bool:
        if self.is_admin_mode:
            return True
        if not self.store.exists('user'):
            return True
        return ServerProtocol.is_admin_role(self.store.get('user').get('role', ''))

    def apply_active_server(self):
        if not self.store.exists('servers_config'):
            self.init_servers_config()
        data = self.store.get('servers_config')
        servers = data.get('list', [])
        idx = data.get('active_index', 0)
        if not servers:
            return
        if idx >= len(servers):
            idx = 0
        active_srv = servers[idx]
        self.local_server_ip = str(active_srv.get('local_ip', '192.168.1.100')).strip()
        self.external_server_ip = str(active_srv.get('ext_ip', '')).strip()
        self.active_server_ip = self.local_server_ip or self.external_server_ip
        self.store.put(
            'config',
            ip=self.local_server_ip,
            ext_ip=self.external_server_ip,
            server_pin=str(active_srv.get('pin', '') or ''),
        )
        self._working_ping_url = None
        self._ping_generation = getattr(self, '_ping_generation', 0) + 1
        self.order_tracking_enabled = False
        self.tv_display_enabled = False
        self._tracking_config_fetched = False
        self._last_tables_sig = None

        if hasattr(self, 'btn_tables_tv') and self.btn_tables_tv:
            self.btn_tables_tv.size = (0, 0)
            self.btn_tables_tv.opacity = 0
            self.btn_tables_tv.disabled = True

        store_name = self.fix_text(active_srv.get('name', 'Restaurant'))
        if hasattr(self, 'lbl_dash_store_name') and self.lbl_dash_store_name:
            self.lbl_dash_store_name.text = store_name
        if hasattr(self, 'lbl_current_restaurant') and self.lbl_current_restaurant:
            self.lbl_current_restaurant.text = store_name
        if hasattr(self, 'icon_chevron_restaurant') and self.icon_chevron_restaurant:
            self.icon_chevron_restaurant.opacity = 0 if len(servers) <= 1 else 1

        can_switch = self._can_manage_servers()
        if hasattr(self, 'btn_current_restaurant') and self.btn_current_restaurant:
            if not can_switch:
                self.btn_current_restaurant.opacity = 0
                self.btn_current_restaurant.height = 0
                self.btn_current_restaurant.disabled = True
            else:
                self.btn_current_restaurant.opacity = 1
                self.btn_current_restaurant.height = dp(48)
                self.btn_current_restaurant.disabled = False

        if self.status_bar_label and self.status_bar_bg:
            self.status_bar_label.text = 'Vérification du réseau...'
            self.status_bar_bg.md_bg_color = (0.72, 0.42, 0.0, 1)
            self.status_bar_bg.line_color = (0.58, 0.34, 0.0, 1)
            if self.status_bar_icon:
                self.status_bar_icon.icon = 'wifi-sync'
        if hasattr(self, 'login_status_icon'):
            self.login_status_icon.text_color = (0.95, 0.65, 0.1, 1)
        self.check_server_heartbeat(0)

    def check_server_heartbeat(self, dt):
        if self.sync_paused:
            self.is_server_reachable = False
            self._working_ping_url = None
            if self.status_bar_label and self.status_bar_bg:
                self.status_bar_label.text = 'Synchronisation arrêtée (PAUSE)'
                self.status_bar_bg.md_bg_color = (0.78, 0.12, 0.12, 1)
                self.status_bar_bg.line_color = (0.62, 0.08, 0.08, 1)
                if self.status_bar_icon:
                    self.status_bar_icon.icon = 'pause-circle-outline'
            return
        if getattr(self, '_heartbeat_in_flight', False):
            if (time.monotonic() - getattr(self, '_heartbeat_started_at', 0)) < 10.0:
                return
        threading.Thread(target=self._fast_heartbeat_worker, daemon=True).start()

    def _fast_heartbeat_worker(self):
        self._heartbeat_in_flight = True
        self._heartbeat_started_at = time.monotonic()
        gen = getattr(self, '_ping_generation', 0)

        try:
            ext_ip = str(self.external_server_ip).strip()
            loc_ip = str(self.local_server_ip).strip()
            clean_ext = ext_ip.replace('https://', '').replace('http://', '').strip('/')
            clean_loc = loc_ip.replace('http://', '').replace('https://', '').strip('/')
            headers = ApiClient.build_headers(extra={'Connection': 'keep-alive'})

            def _new_session():
                s = requests.Session()
                adapter = HTTPAdapter(pool_connections=4, pool_maxsize=4)
                s.mount('http://', adapter)
                s.mount('https://', adapter)
                return s

            session = getattr(self, '_heartbeat_session', None)
            if session is None or getattr(self, '_heartbeat_session_gen', -1) != gen:
                if session is not None:
                    try:
                        session.close()
                    except Exception:
                        pass
                session = _new_session()
                self._heartbeat_session = session
                self._heartbeat_session_gen = gen
                self._working_ping_url = None
                self._local_probe_counter = 0

            is_online = False
            pin_rejected = False
            confirmed_ip = loc_ip or ext_ip
            ping_ms = 0

            def _is_local_url(u: str) -> bool:
                return bool(clean_loc and clean_loc in u and not (clean_ext and clean_ext in u))

            def _measure(sess, target_url: str, timeout_s: float = 2.0):
                t0 = time.perf_counter()
                resp = sess.get(target_url, headers=headers, timeout=timeout_s, verify=False)
                ms = max(1, int((time.perf_counter() - t0) * 1000))
                return resp, ms

            cached_url = getattr(self, '_working_ping_url', None)
            if cached_url:
                try:
                    res, elapsed_ms = _measure(session, cached_url, 2.0)
                    if res.status_code == 200:
                        is_online = True
                        ping_ms = elapsed_ms
                        final_u = str(getattr(res, 'url', '') or cached_url)
                        self._working_ping_url = final_u
                        confirmed_ip = ext_ip if (clean_ext and clean_ext in final_u) else loc_ip
                    elif res.status_code == 403:
                        pin_rejected = True
                        self._working_ping_url = None
                    else:
                        self._working_ping_url = None
                except requests.exceptions.RequestException:
                    try:
                        session.close()
                    except Exception:
                        pass
                    session = _new_session()
                    self._heartbeat_session = session
                    self._heartbeat_session_gen = gen
                    try:
                        res, elapsed_ms = _measure(session, cached_url, 1.5)
                        if res.status_code == 200:
                            is_online = True
                            ping_ms = elapsed_ms
                            final_u = str(getattr(res, 'url', '') or cached_url)
                            self._working_ping_url = final_u
                            confirmed_ip = ext_ip if (clean_ext and clean_ext in final_u) else loc_ip
                        elif res.status_code == 403:
                            pin_rejected = True
                            self._working_ping_url = None
                        else:
                            self._working_ping_url = None
                    except Exception:
                        self._working_ping_url = None

            if is_online and confirmed_ip == ext_ip and clean_loc:
                cnt = getattr(self, '_local_probe_counter', 0) + 1
                self._local_probe_counter = cnt
                if cnt % 6 == 0:
                    loc_urls = [f'http://{clean_loc}/api/ping'] if ':' in clean_loc else [f'http://{clean_loc}:{API_PORT}/api/ping', f'http://{clean_loc}/api/ping']
                    for loc_url in loc_urls:
                        try:
                            t0 = time.perf_counter()
                            r_loc = requests.get(loc_url, headers=headers, timeout=0.6, verify=False)
                            if r_loc.status_code == 200:
                                loc_ms = max(1, int((time.perf_counter() - t0) * 1000))
                                self._working_ping_url = str(getattr(r_loc, 'url', '') or loc_url)
                                confirmed_ip = loc_ip
                                ping_ms = loc_ms
                                try:
                                    r_warm, warm_ms = _measure(session, self._working_ping_url, 0.8)
                                    if r_warm.status_code == 200:
                                        ping_ms = warm_ms
                                except Exception:
                                    pass
                                break
                        except Exception:
                            continue

            if not is_online and gen == getattr(self, '_ping_generation', 0):
                urls_to_test = ApiClient.candidate_urls(loc_ip, ext_ip, '/api/ping')
                if urls_to_test:
                    def _probe_one(u):
                        try:
                            t0 = time.perf_counter()
                            r = requests.get(u, headers=headers, timeout=2.0, verify=False)
                            ms = max(1, int((time.perf_counter() - t0) * 1000))
                            return u, r.status_code, str(getattr(r, 'url', '') or u), ms
                        except Exception:
                            return u, None, u, 9999

                    with concurrent.futures.ThreadPoolExecutor(max_workers=min(len(urls_to_test), 4)) as ex:
                        results = list(ex.map(_probe_one, urls_to_test))

                    ok_results = [item for item in results if item[1] == 200]
                    if any(item[1] == 403 for item in results):
                        pin_rejected = True

                    if ok_results:
                        ok_results.sort(key=lambda item: (0 if _is_local_url(item[2]) else 1, item[3]))
                        _, _, best_url, best_ms = ok_results[0]
                        is_online = True
                        ping_ms = best_ms
                        self._working_ping_url = best_url
                        confirmed_ip = ext_ip if (clean_ext and clean_ext in best_url) else loc_ip

                        try:
                            r1, ms1 = _measure(session, best_url, 2.0)
                            if r1.status_code == 200:
                                ping_ms = ms1
                                conn_hdr = str(r1.headers.get('Connection', '') or '').lower()
                                if conn_hdr != 'close':
                                    r2, ms2 = _measure(session, best_url, 2.0)
                                    if r2.status_code == 200:
                                        ping_ms = ms2
                        except Exception:
                            pass

            if gen != getattr(self, '_ping_generation', 0):
                return

            if not is_online and pin_rejected:
                Clock.schedule_once(lambda dt: self.notify('Code PIN du serveur incorrect !', 'error'), 0)
            self._finalize_ping_ui(is_online, ping_ms, confirmed_ip)
        finally:
            self._heartbeat_in_flight = False

    @mainthread
    def _finalize_ping_ui(self, success: bool, ping_ms: int, confirmed_ip: str):
        if success:
            self.last_ping = ping_ms
            if confirmed_ip:
                self.active_server_ip = confirmed_ip
            self._on_heartbeat_success()
            if hasattr(self, 'login_status_icon'):
                self.login_status_icon.text_color = (0.1, 0.85, 0.35, 1)
        else:
            self._on_heartbeat_fail_final()
            if hasattr(self, 'login_status_icon'):
                self.login_status_icon.text_color = (0.95, 0.25, 0.25, 1)

    def _check_monthly_cache_refresh(self):
        try:
            if not self.store or not self.is_server_reachable:
                return
            now = time.time()
            cache_ttl_seconds = 30 * 86400
            if not self.store.exists('cache_meta'):
                self.store.put('cache_meta', last_clean=now)
                return
            last_clean = float(self.store.get('cache_meta').get('last_clean', 0) or 0)
            if now - last_clean < cache_ttl_seconds:
                return

            self.store.put('cache_meta', last_clean=now)
            if self.cache_store:
                for c_key in list(self.cache_store.keys()):
                    if c_key.startswith('cart_') and self.offline_store and self.offline_store.exists(f'offline_{c_key[5:]}'):
                        continue
                    try:
                        self.cache_store.delete(c_key)
                    except Exception:
                        pass
            if self.image_cache and os.path.exists(self.image_cache.cache_dir):
                self.image_cache.clear_memory_cache()
                for img_file in os.listdir(self.image_cache.cache_dir):
                    img_path = os.path.join(self.image_cache.cache_dir, img_file)
                    if os.path.isfile(img_path):
                        try:
                            os.remove(img_path)
                        except Exception:
                            pass
            self.active_downloads.clear()
            if self.sm and self.sm.current != 'login':
                self.load_products()
                if self.is_admin_mode:
                    self.fetch_entities('account')
                    self.fetch_entities('supplier')
        except Exception:
            pass

    def _on_heartbeat_success(self):
        was_reachable = self.is_server_reachable
        self.is_server_reachable = True
        self.silent_user_check()
        if self.offline_store and list(self.offline_store.keys()):
            self.process_offline_queue()
        self._check_monthly_cache_refresh()

        if self.is_offline_mode:
            self.is_offline_mode = False
            net_lbl = 'Local' if self.active_server_ip == self.local_server_ip else 'Externe'
            self.notify(f'Connexion rétablie ({net_lbl})', 'success')
            self.load_products()
            if self.is_admin_mode:
                self.fetch_entities('account')
                self.fetch_entities('supplier')
            if self.sm and self.sm.current == 'tables':
                self.fetch_tables(manual=False)
        elif not was_reachable and self.sm and self.sm.current in ('order', 'manage_products'):
            self.load_products()

        if not self._notify_event:
            self._reset_notification_state(0)

    def _on_heartbeat_fail_final(self):
        if self.is_server_reachable:
            self.is_server_reachable = False
            self.is_offline_mode = True
            self.notify('Mode hors ligne (connexion perdue)', 'error')
        if not self._notify_event:
            self._reset_notification_state(0)

    def notify(self, text: str, msg_type: str = 'info'):
        if threading.current_thread() is threading.main_thread():
            self._apply_notify_ui(str(text), msg_type)
        else:
            Clock.schedule_once(lambda dt, t=str(text), m=msg_type: self._apply_notify_ui(t, m), 0)

    def _apply_notify_ui(self, text: str, msg_type: str):
        if not self.status_bar_label or not self.status_bar_bg:
            return
        styles = {
            'success': ((0.05, 0.56, 0.26, 1), (0.04, 0.44, 0.20, 1), 'check-circle-outline'),
            'error': ((0.80, 0.12, 0.14, 1), (0.64, 0.08, 0.10, 1), 'alert-circle-outline'),
            'warning': ((0.88, 0.46, 0.02, 1), (0.72, 0.36, 0.0, 1), 'alert-outline'),
            'info': ((0.14, 0.36, 0.65, 1), (0.10, 0.28, 0.54, 1), 'information-outline'),
        }
        bg_c, line_c, ico_name = styles.get(msg_type, styles['info'])
        Animation.cancel_all(self.status_bar_bg)
        self.status_bar_label.markup = False
        self.status_bar_label.text = ar_visual(text)
        if self.status_bar_icon:
            self.status_bar_icon.icon = ico_name
            self.status_bar_icon.text_color = (1, 1, 1, 1)
        Animation(md_bg_color=bg_c, line_color=line_c, duration=0.18).start(self.status_bar_bg)
        if self._notify_event:
            self._notify_event.cancel()
        self._notify_event = Clock.schedule_once(self._reset_notification_state, 3.0)

    def _reset_notification_state(self, dt):
        if not self.status_bar_label or not self.status_bar_bg:
            return
        self.status_bar_label.markup = True
        self._notify_event = None
        if self.sync_paused:
            self.status_bar_label.text = 'Synchronisation arrêtée (PAUSE)'
            self.status_bar_bg.md_bg_color = (0.78, 0.12, 0.12, 1)
            self.status_bar_bg.line_color = (0.62, 0.08, 0.08, 1)
            if self.status_bar_icon:
                self.status_bar_icon.icon = 'pause-circle-outline'
                self.status_bar_icon.text_color = (1, 1, 1, 1)
            return

        pending = len([
            k for k in self.offline_store.keys()
            if not self.offline_store.get(k).get('synced', False)
        ])
        sync_errors = len([
            k for k in self.offline_store.keys()
            if not self.offline_store.get(k).get('synced', False)
            and self.offline_store.get(k).get('sync_error')
        ])

        ping_display = ''
        bg_color = (0.14, 0.16, 0.20, 1)
        line_color = (0.24, 0.27, 0.33, 1)
        ico_name = 'wifi-off'
        ico_col = (0.78, 0.82, 0.88, 1)

        if self.is_server_reachable:
            is_ext = self.active_server_ip != self.local_server_ip
            green_limit = 180 if is_ext else 100
            orange_limit = 350 if is_ext else 250
            if self.last_ping < green_limit:
                bg_color = (0.05, 0.56, 0.26, 1)
                line_color = (0.04, 0.44, 0.20, 1)
            elif self.last_ping < orange_limit:
                bg_color = (0.85, 0.45, 0.0, 1)
                line_color = (0.70, 0.35, 0.0, 1)
            else:
                bg_color = (0.78, 0.12, 0.12, 1)
                line_color = (0.62, 0.08, 0.08, 1)
            ico_name = 'wifi'
            ico_col = (1, 1, 1, 1)
            ping_display = f' • [color=FFFFFF][b]{self.last_ping}ms[/b][/color]'

        if sync_errors > 0:
            self.status_bar_bg.md_bg_color = (0.78, 0.12, 0.12, 1)
            self.status_bar_bg.line_color = (0.62, 0.08, 0.08, 1)
            if self.status_bar_icon:
                self.status_bar_icon.icon = 'alert-circle-outline'
                self.status_bar_icon.text_color = (1, 1, 1, 1)
            self.status_bar_label.text = f'Erreurs de sync : {sync_errors}{ping_display}'
        elif pending > 0:
            self.status_bar_bg.md_bg_color = (0.85, 0.45, 0.0, 1)
            self.status_bar_bg.line_color = (0.70, 0.35, 0.0, 1)
            if self.status_bar_icon:
                self.status_bar_icon.icon = 'cloud-sync-outline'
                self.status_bar_icon.text_color = (1, 1, 1, 1)
            self.status_bar_label.text = f'En attente : {pending}{ping_display}'
        elif self.is_server_reachable:
            net = 'Local' if self.active_server_ip == self.local_server_ip else 'Ext'
            self.status_bar_bg.md_bg_color = bg_color
            self.status_bar_bg.line_color = line_color
            if self.status_bar_icon:
                self.status_bar_icon.icon = ico_name
                self.status_bar_icon.text_color = ico_col
            self.status_bar_label.text = f'Connecté ({net}){ping_display}'
        else:
            self.status_bar_bg.md_bg_color = (0.14, 0.16, 0.20, 1)
            self.status_bar_bg.line_color = (0.24, 0.27, 0.33, 1)
            if self.status_bar_icon:
                self.status_bar_icon.icon = 'wifi-off'
                self.status_bar_icon.text_color = (0.78, 0.82, 0.88, 1)
            self.status_bar_label.text = 'Hors Ligne'

    def show_server_error_dialog(self, title: str, message: str):
        if getattr(self, 'server_alert_dialog', None):
            try:
                self.server_alert_dialog.dismiss()
            except Exception:
                pass
        self.server_alert_dialog = self._ui_info_dialog(
            title=self.fix_text(title),
            message=self.fix_text(str(message)),
            button_text='COMPRIS',
            icon='alert-circle-outline',
            markup=True,
        )

    def _build_login_screen(self):
        screen = MDScreen(name='login')
        screen.md_bg_color = (0.98, 0.96, 0.93, 1)
        layout = MDFloatLayout()

        top_banner = MDCard(
            size_hint=(1, 0.43),
            pos_hint={'top': 1},
            radius=[0, 0, 36, 36],
            elevation=0,
            md_bg_color=(0.74, 0.20, 0.13, 1),
        )
        layout.add_widget(top_banner)

        accent_strip = MDCard(
            size_hint=(0.46, None),
            height=dp(5),
            pos_hint={'center_x': 0.5, 'top': 0.945},
            radius=[3],
            elevation=0,
            md_bg_color=(0.95, 0.72, 0.25, 0.85),
        )
        layout.add_widget(accent_strip)

        banner_brand = MDBoxLayout(
            orientation='horizontal',
            adaptive_size=True,
            spacing=dp(6),
            pos_hint={'top': 0.978, 'x': 0.04},
        )
        banner_brand.add_widget(
            MDIcon(
                icon='silverware-fork-knife',
                theme_text_color='Custom',
                text_color=(1, 0.86, 0.58, 0.92),
                font_size='18sp',
                size_hint=(None, None),
                size=(dp(20), dp(20)),
                pos_hint={'center_y': 0.5},
            )
        )
        banner_brand.add_widget(
            MDLabel(
                text='SERVICE & GESTION',
                font_style='Caption',
                bold=True,
                theme_text_color='Custom',
                text_color=(1, 0.92, 0.82, 0.92),
                adaptive_width=True,
                pos_hint={'center_y': 0.5},
            )
        )
        layout.add_widget(banner_brand)

        top_right = MDBoxLayout(
            orientation='horizontal',
            adaptive_size=True,
            spacing=dp(6),
            pos_hint={'top': 0.98, 'right': 0.97},
        )
        status_pill = MDCard(
            size_hint=(None, None),
            size=(dp(34), dp(34)),
            radius=[17],
            elevation=0,
            md_bg_color=(1, 1, 1, 0.16),
            line_color=(1, 0.86, 0.65, 0.35),
            line_width=1,
            pos_hint={'center_y': 0.5},
        )
        s_fl = MDFloatLayout()
        self.login_status_icon = MDIcon(
            icon='circle',
            font_size='14sp',
            size_hint=(None, None),
            size=(dp(16), dp(16)),
            halign='center',
            valign='middle',
            pos_hint={'center_x': 0.5, 'center_y': 0.5},
            theme_text_color='Custom',
            text_color=(0.95, 0.65, 0.1, 1),
        )
        s_fl.add_widget(self.login_status_icon)
        status_pill.add_widget(s_fl)
        top_right.add_widget(status_pill)
        top_right.add_widget(
            self._ui_icon_pill(
                'cog-outline',
                (1, 1, 1, 0.18),
                (1, 0.95, 0.88, 1),
                on_release=self.open_ip_settings,
                size_dp=38,
                radius=19,
                icon_size='21sp',
                border_color=(1, 0.86, 0.65, 0.35),
            )
        )
        layout.add_widget(top_right)

        card_login = MDCard(
            orientation='vertical',
            size_hint=(0.89, None),
            adaptive_height=True,
            pos_hint={'center_x': 0.5, 'center_y': 0.51},
            padding=[dp(22), dp(24), dp(22), dp(22)],
            spacing=dp(12),
            radius=[26, 26, 26, 26],
            elevation=3,
            md_bg_color=(1, 1, 1, 1),
            line_color=(0.91, 0.82, 0.74, 1),
            line_width=1.2,
        )

        icon_badge = self._ui_icon_pill(
            'silverware-fork-knife',
            (1, 0.93, 0.85, 1),
            (0.74, 0.20, 0.13, 1),
            size_dp=76,
            radius=38,
            icon_size='38sp',
            border_color=(0.92, 0.76, 0.58, 1),
        )
        icon_badge.pos_hint = {'center_x': 0.5}
        card_login.add_widget(icon_badge)

        title_box = MDBoxLayout(orientation='vertical', size_hint_y=None, adaptive_height=True, spacing=dp(2))
        title_box.add_widget(
            MDLabel(
                text=APP_NAME,
                halign='center',
                font_style='H5',
                bold=True,
                adaptive_height=True,
                theme_text_color='Custom',
                text_color=(0.22, 0.12, 0.09, 1),
            )
        )
        title_box.add_widget(
            MDLabel(
                text='Espace Restaurant & Cuisine',
                halign='center',
                font_style='Caption',
                bold=True,
                theme_text_color='Custom',
                text_color=(0.58, 0.42, 0.34, 1),
                adaptive_height=True,
            )
        )
        card_login.add_widget(title_box)

        self.btn_current_restaurant = MDCard(
            orientation='horizontal',
            size_hint=(1, None),
            height=dp(48),
            radius=[12, 12, 12, 12],
            md_bg_color=(0.99, 0.95, 0.90, 1),
            line_color=(0.90, 0.76, 0.62, 1),
            line_width=1,
            padding=[dp(14), 0, dp(12), 0],
            spacing=dp(10),
            ripple_behavior=True,
            elevation=0,
            on_release=self.open_restaurant_selector,
        )
        self.btn_current_restaurant.add_widget(
            MDIcon(
                icon='store-marker-outline',
                theme_text_color='Custom',
                text_color=(0.74, 0.20, 0.13, 1),
                font_size='21sp',
                size_hint=(None, None),
                size=(dp(22), dp(22)),
                pos_hint={'center_y': 0.5},
            )
        )
        self.lbl_current_restaurant = MDLabel(
            text='Chargement...',
            theme_text_color='Custom',
            text_color=(0.45, 0.15, 0.10, 1),
            bold=True,
            halign='center',
            valign='middle',
            font_name='ArabicFont',
            font_size='15sp',
            shorten=True,
        )
        self.btn_current_restaurant.add_widget(self.lbl_current_restaurant)
        self.icon_chevron_restaurant = MDIcon(
            icon='chevron-down',
            theme_text_color='Custom',
            text_color=(0.74, 0.20, 0.13, 1),
            font_size='22sp',
            size_hint=(None, None),
            size=(dp(22), dp(22)),
            pos_hint={'center_y': 0.5},
        )
        self.btn_current_restaurant.add_widget(self.icon_chevron_restaurant)
        card_login.add_widget(self.btn_current_restaurant)

        saved_user = self.current_user_name or 'ADMIN'
        user_card = MDCard(
            orientation='horizontal',
            size_hint=(1, None),
            height=dp(64),
            radius=[12],
            elevation=0,
            md_bg_color=(0.99, 0.97, 0.95, 1),
            line_color=(0.89, 0.80, 0.72, 1),
            line_width=1.1,
            padding=[dp(14), dp(8), dp(12), dp(4)],
            spacing=dp(10),
        )
        user_card.add_widget(
            MDIcon(
                icon='account-outline',
                theme_text_color='Custom',
                text_color=(0.74, 0.20, 0.13, 1),
                font_size='22sp',
                size_hint_x=None,
                width=dp(24),
                pos_hint={'center_y': 0.5},
            )
        )
        self.username_field = SmartTextField(
            hint_text='Utilisateur',
            text=saved_user,
            mode='line',
            active_line=False,
            line_color_normal=(0, 0, 0, 0),
            line_color_focus=(0, 0, 0, 0),
            text_color_focus=(0.22, 0.12, 0.09, 1),
            hint_text_color_normal=(0.56, 0.42, 0.35, 1),
            hint_text_color_focus=(0.74, 0.20, 0.13, 1),
            pos_hint={'center_y': 0.5},
        )
        user_card.add_widget(self.username_field)
        self._bind_card_focus(user_card, self.username_field)
        card_login.add_widget(user_card)

        pass_card = MDCard(
            orientation='horizontal',
            size_hint=(1, None),
            height=dp(64),
            radius=[12],
            elevation=0,
            md_bg_color=(0.99, 0.97, 0.95, 1),
            line_color=(0.89, 0.80, 0.72, 1),
            line_width=1.1,
            padding=[dp(14), dp(8), dp(6), dp(4)],
            spacing=dp(10),
        )
        pass_card.add_widget(
            MDIcon(
                icon='lock-outline',
                theme_text_color='Custom',
                text_color=(0.74, 0.20, 0.13, 1),
                font_size='22sp',
                size_hint_x=None,
                width=dp(24),
                pos_hint={'center_y': 0.5},
            )
        )
        self.password_field = SmartTextField(
            hint_text='Mot de passe',
            password=True,
            mode='line',
            active_line=False,
            line_color_normal=(0, 0, 0, 0),
            line_color_focus=(0, 0, 0, 0),
            text_color_focus=(0.22, 0.12, 0.09, 1),
            hint_text_color_normal=(0.56, 0.42, 0.35, 1),
            hint_text_color_focus=(0.74, 0.20, 0.13, 1),
            pos_hint={'center_y': 0.5},
        )
        self.password_field.bind(on_text_validate=self.do_login)
        btn_eye = MDIconButton(
            icon='eye-off-outline',
            theme_text_color='Custom',
            text_color=(0.55, 0.38, 0.32, 1),
            icon_size='20sp',
            pos_hint={'center_y': 0.5},
            on_release=lambda b: [
                setattr(self.password_field, 'password', not self.password_field.password),
                setattr(b, 'icon', 'eye-off-outline' if self.password_field.password else 'eye-outline'),
            ],
        )
        pass_card.add_widget(self.password_field)
        pass_card.add_widget(btn_eye)
        self._bind_card_focus(pass_card, self.password_field, (btn_eye,))
        card_login.add_widget(pass_card)

        card_login.add_widget(
            self._ui_card_btn(
                'SE CONNECTER',
                (0.74, 0.20, 0.13, 1),
                icon='login',
                height=52,
                font_size='16sp',
                elevation=2,
                on_release=self.do_login,
            )
        )
        layout.add_widget(card_login)

        layout.add_widget(
            MDLabel(
                text=f'{APP_NAME} v{APP_VERSION} © {COPYRIGHT_YEAR}',
                halign='center',
                pos_hint={'center_x': 0.5, 'y': 0.025},
                size_hint_y=None,
                height=dp(20),
                font_style='Caption',
                bold=True,
                theme_text_color='Custom',
                text_color=(0.48, 0.34, 0.28, 1),
            )
        )
        screen.add_widget(layout)
        return screen

    def do_login(self, x=None):
        now = time.time()
        if getattr(self, '_is_logging_in', False) or (now - getattr(self, '_last_login_click_time', 0) < 1.2):
            return
        self._last_login_click_time = now

        username = self.username_field.get_value().strip()
        password = self.password_field.get_value().strip()
        if not username:
            self.show_login_error_dialog("Veuillez saisir votre nom d'utilisateur.")
            return
        self._is_logging_in = True
        self.notify('Connexion en cours...', 'info')
        threading.Thread(target=self._threaded_login_worker, args=(username, password), daemon=True).start()

    def _threaded_login_worker(self, username: str, password: str):
        payload = {'username': username, 'password': password}
        urls_to_test = ApiClient.candidate_urls(self.local_server_ip, self.external_server_ip, '/api/login')
        pin = ''
        if self.store.exists('servers_config'):
            cfg = self.store.get('servers_config')
            idx = cfg.get('active_index', 0)
            srvs = cfg.get('list', [])
            if srvs and idx < len(srvs):
                pin = srvs[idx].get('pin', '')
        headers = ApiClient.build_headers(pin=pin, extra={'Connection': 'close'})
        clean_ext = str(self.external_server_ip or '').replace('https://', '').replace('http://', '').strip('/')

        success_res = None
        http_status = None
        winning_ip = self.local_server_ip

        for url in urls_to_test:
            try:
                res = requests.post(url, json=payload, headers=headers, timeout=5.0, verify=False)
                http_status = res.status_code
                try:
                    body_json = res.json()
                except Exception:
                    body_json = {}
                if res.status_code == 200:
                    success_res = body_json
                    winning_ip = self.external_server_ip if (clean_ext and clean_ext in url) else self.local_server_ip
                    break
                if res.status_code in (401, 403, 404):
                    success_res = body_json
                    if res.status_code == 403 and not success_res.get('message'):
                        success_res['message'] = 'Accès refusé : Code PIN serveur invalide.'
                    break
            except Exception:
                continue

        if success_res is not None:
            Clock.schedule_once(lambda dt: self._handle_threaded_login_result(success_res, http_status, winning_ip), 0)
        else:
            Clock.schedule_once(lambda dt: self.check_offline_access('Serveur inaccessible (hors ligne)'), 0)

    def _handle_threaded_login_result(self, res: dict, http_status: int, winning_ip: str):
        self._is_logging_in = False
        if winning_ip:
            self.active_server_ip = winning_ip
        if http_status == 200 and res.get('status') == 'success':
            self.is_server_reachable = True
            self.login_success(res)
        elif http_status == 403:
            self.show_login_error_dialog(ServerProtocol.translate_server_error_fr(res.get('message', 'Code PIN invalide.')))
        elif http_status == 401:
            self.show_login_error_dialog(ServerProtocol.translate_server_error_fr(res.get('message', 'Identifiants incorrects.')))
        else:
            self.check_offline_access(ServerProtocol.translate_server_error_fr(res.get('message', 'Identifiants incorrects.')))

    def login_success(self, res: dict):
        self.current_user_name = self.username_field.get_value().strip()
        self.current_user_role = str(res.get('role', '')).strip()
        self.is_admin_mode = ServerProtocol.is_admin_role(self.current_user_role)

        self.store.put('user', name=self.current_user_name, role=self.current_user_role)
        self.store.put('credentials', username=self.current_user_name, password=self.password_field.get_value().strip())
        self.store.put('session', logged_in=True, username=self.current_user_name, role=self.current_user_role)
        self.is_offline_mode = False
        self.is_server_reachable = True

        self.notify(f'Bienvenue {self.current_user_name}', 'success')
        self._enter_authenticated_home()

    def _enter_authenticated_home(self):
        self.fetch_tracking_config()
        self.load_products()
        self.fetch_categories()

        if self.is_admin_mode:
            self.stop_refresh()
            self.fetch_entities('account')
            self.fetch_entities('supplier')
            self.update_dashboard_layout()
            self.sm.current = 'dashboard'
            self.start_admin_auto_refresh()
        else:
            self.stop_admin_auto_refresh()
            self.update_tables_header()
            self.sm.current = 'tables'
            self.fetch_tables(manual=False)
            self.start_refresh()

    def silent_user_check(self):
        if not self.store.exists('credentials'):
            return
        creds = self.store.get('credentials')
        user = creds.get('username', '')
        pwd = creds.get('password', '')
        if not user or self.sm.current == 'login':
            return

        def on_silent_success(req, res):
            if not isinstance(res, dict) or res.get('status') != 'success':
                return
            new_role = str(res.get('role', '')).strip()
            new_is_admin = ServerProtocol.is_admin_role(new_role)
            if new_is_admin != self.is_admin_mode:
                self.current_user_role = new_role
                self.is_admin_mode = new_is_admin
                self.store.put('user', name=self.current_user_name, role=new_role)
                self.store.put('session', logged_in=True, username=self.current_user_name, role=new_role)
                self.notify('Mode Administrateur activé' if new_is_admin else 'Mode Serveur activé', 'info')
                self._enter_authenticated_home()

        UrlRequest(
            f'{self.api_base}/api/login',
            req_body=json.dumps({'username': user, 'password': pwd}),
            method='POST',
            on_success=on_silent_success,
        )

    def show_login_error_dialog(self, message: str):
        if getattr(self, 'login_error_dialog', None):
            try:
                self.login_error_dialog.dismiss()
            except Exception:
                pass
        self.login_error_dialog = self._ui_info_dialog(
            title='Erreur de connexion',
            message=f'{message}\n\nVeuillez vérifier vos informations.',
            button_text='RÉESSAYER',
            icon='account-alert-outline',
            markup=False,
        )

    def check_offline_access(self, error_msg_if_failed: str = 'Erreur de connexion'):
        self._is_logging_in = False
        if self.store.exists('credentials'):
            creds = self.store.get('credentials')
            if (
                self.username_field.get_value().strip() == creds.get('username', '')
                and self.password_field.get_value().strip() == creds.get('password', '')
            ):
                if self.cache_store.exists('tables') or self.cache_store.exists('products'):
                    self.notify('Mode Hors Ligne', 'warning')
                    self.is_offline_mode = True
                    self.current_user_name = self.username_field.get_value().strip()
                    if self.store.exists('user'):
                        self.current_user_role = self.store.get('user').get('role', '')
                    self.is_admin_mode = ServerProtocol.is_admin_role(self.current_user_role)
                    self.store.put('session', logged_in=True, username=self.current_user_name, role=self.current_user_role)
                    if self.cache_store.exists('clients'):
                        self.all_clients = self.cache_store.get('clients').get('data', [])
                    if self.cache_store.exists('suppliers'):
                        self.all_suppliers = self.cache_store.get('suppliers').get('data', [])
                    self._enter_authenticated_home()
                    return
                self.show_login_error_dialog('Aucune donnée locale enregistrée pour le mode hors ligne.')
                return
        self.show_login_error_dialog(error_msg_if_failed)

    def confirm_logout(self, instance=None):
        def _perform_logout():
            self.stop_refresh()
            self.stop_admin_auto_refresh()
            if self.store.exists('credentials'):
                self.store.delete('credentials')
            if self.store.exists('session'):
                self.store.put('session', logged_in=False, username=self.current_user_name, role='')
            self.apply_active_server()
            if self.password_field:
                self.password_field.set_raw_value('')
            self.sm.current = 'login'
            self.notify('Déconnecté avec succès', 'info')

        if not self.is_server_reachable:
            self.logout_diag = self._ui_confirm_dialog(
                title='Attention : Hors Ligne',
                message=(
                    "Le serveur est inaccessible !\n"
                    "Si vous vous déconnectez maintenant, vous ne pourrez plus vous reconnecter "
                    "tant que la liaison avec le serveur n'est pas rétablie.\n\n"
                    "Voulez-vous vraiment continuer ?"
                ),
                confirm_text='SE DÉCONNECTER',
                icon='wifi-off',
                confirm_icon='logout',
                on_confirm=_perform_logout,
            )
        else:
            self.logout_diag = self._ui_confirm_dialog(
                title='Déconnexion',
                message='Voulez-vous vraiment vous déconnecter ?',
                confirm_text='DÉCONNECTER',
                icon='logout',
                confirm_icon='logout',
                accent_color=(0.82, 0.12, 0.12, 1),
                soft_bg=(0.96, 0.97, 0.99, 1),
                border_color=(0.88, 0.90, 0.94, 1),
                on_confirm=_perform_logout,
            )

    def _fast_ping_thread(self, index: int, srv: dict):
        urls = ApiClient.candidate_urls(srv.get('local_ip', ''), srv.get('ext_ip', ''), '/api/ping')
        headers = ApiClient.build_headers(pin=srv.get('pin', ''), extra={'Connection': 'close'})
        is_online = False
        for url in urls:
            try:
                res = requests.get(url, headers=headers, timeout=1.5, verify=False)
                if res.status_code == 200:
                    is_online = True
                    break
            except Exception:
                continue
        Clock.schedule_once(lambda dt: self._handle_ping_result(index, is_online), 0)

    def _handle_ping_result(self, index: int, is_online: bool):
        self._update_store_status_ui(index, is_online)
        self.verified_stores_count = getattr(self, 'verified_stores_count', 0) + 1
        if self.verified_stores_count >= getattr(self, 'total_stores_to_check', 0):
            self.is_refreshing_stores = False
            if hasattr(self, 'btn_refresh_resto'):
                self.btn_refresh_resto.disabled = False
            if getattr(self, 'force_unlock_event', None):
                self.force_unlock_event.cancel()

    @mainthread
    def _update_store_status_ui(self, index: int, is_online: bool):
        if getattr(self, 'dialog_select_resto', None) and self.dialog_select_resto.parent:
            self.store_online_flags[index] = is_online
            icon_w = self.store_status_icons.get(index)
            lbl_w = self.store_status_labels.get(index)
            if icon_w and lbl_w:
                icon_w.theme_text_color = 'Custom'
                if is_online:
                    icon_w.icon = 'wifi'
                    icon_w.text_color = (0.04, 0.62, 0.25, 1)
                    lbl_w.text = 'En ligne'
                    lbl_w.theme_text_color = 'Custom'
                    lbl_w.text_color = (0.04, 0.62, 0.25, 1)
                else:
                    icon_w.icon = 'wifi-off'
                    icon_w.text_color = (0.82, 0.14, 0.14, 1)
                    lbl_w.text = 'Hors ligne'
                    lbl_w.theme_text_color = 'Error'

    def _on_store_selected(self, index: int):
        data = self.store.get('servers_config')
        if index == data.get('active_index', 0):
            if getattr(self, 'dialog_select_resto', None):
                self.dialog_select_resto.dismiss()
            return
        is_online = self.store_online_flags.get(index, False)
        self.store.put('servers_config', list=data.get('list', []), active_index=index)
        self.apply_active_server()
        if getattr(self, 'dialog_select_resto', None):
            self.dialog_select_resto.dismiss()
        if is_online:
            self.notify('Restaurant sélectionné avec succès', 'success')
        else:
            self.notify('Attention : vous êtes passé en mode HORS LIGNE.', 'warning')

    def open_ip_settings(self, instance=None):
        if getattr(self, 'dialog', None):
            try:
                self.dialog.dismiss()
            except Exception:
                pass
            self.dialog = None

        wrapper = MDBoxLayout(
            orientation='vertical',
            spacing=dp(10),
            size_hint_y=None,
            height=min(dp(540), Window.height * 0.80),
            padding=[0, dp(2), 0, 0],
        )
        scroll_view = MDScrollView(size_hint_y=1, bar_width=dp(3))
        content = MDBoxLayout(
            orientation='vertical',
            spacing=dp(12),
            size_hint_y=None,
            adaptive_height=True,
            padding=[0, dp(2), dp(2), dp(6)],
        )

        def _make_section_card():
            return MDCard(
                orientation='vertical',
                padding=dp(12),
                spacing=dp(8),
                size_hint_y=None,
                adaptive_height=True,
                radius=[14],
                elevation=0,
                md_bg_color=(0.97, 0.98, 0.99, 1),
                line_color=(0.88, 0.90, 0.94, 1),
                line_width=1,
            )

        def _add_card_header(parent_card, icon_name: str, title_text: str):
            hdr = MDBoxLayout(orientation='horizontal', spacing=dp(8), size_hint_y=None, height=dp(24))
            hdr.add_widget(MDIcon(icon=icon_name, theme_text_color='Custom', text_color=(0.09, 0.44, 0.84, 1), font_size='19sp', size_hint=(None, None), size=(dp(20), dp(20)), pos_hint={'center_y': 0.5}))
            hdr.add_widget(MDLabel(text=title_text, font_style='Caption', bold=True, theme_text_color='Custom', text_color=(0.09, 0.44, 0.84, 1), size_hint_x=1, pos_hint={'center_y': 0.5}))
            parent_card.add_widget(hdr)

        def _add_action_row(parent_card, title_txt: str, sub_txt: str, icon_name: str, icon_col, bg_col, cb, right_icon='chevron-right', title_col=None):
            row_card = MDCard(
                orientation='horizontal',
                padding=[dp(10), dp(8), dp(10), dp(8)],
                spacing=dp(10),
                size_hint_y=None,
                height=dp(58),
                radius=[11],
                elevation=0,
                md_bg_color=bg_col,
                line_color=(0.89, 0.91, 0.94, 1),
                line_width=1,
                ripple_behavior=True,
                on_release=cb,
            )
            row_card.add_widget(self._ui_icon_pill(icon_name, (icon_col[0], icon_col[1], icon_col[2], 0.12), icon_col, size_dp=36, icon_size='20sp'))
            t_box = MDBoxLayout(orientation='vertical', size_hint_x=1, size_hint_y=None, adaptive_height=True, pos_hint={'center_y': 0.5}, spacing=dp(2))
            t_box.add_widget(self._ui_wrap_label(title_txt, font_style='Subtitle2', bold=True, theme_color='Custom' if title_col else 'Primary', text_color=title_col, min_h=20))
            t_box.add_widget(self._ui_wrap_label(sub_txt, font_style='Caption', theme_color='Secondary', min_h=16))
            t_box.bind(height=lambda inst, val: setattr(row_card, 'height', max(dp(58), val + dp(16))))
            row_card.add_widget(t_box)
            row_card.add_widget(MDIcon(icon=right_icon, theme_text_color='Hint', font_size='21sp', size_hint=(None, None), size=(dp(22), dp(22)), pos_hint={'center_y': 0.5}))
            parent_card.add_widget(row_card)

        status, days_left = self.check_license_validity()
        device_id = self.get_device_id()
        if status == 'ACTIVATED':
            activ_key = self._compute_expected_license_key(device_id)
            lic_card = MDCard(
                orientation='vertical',
                padding=dp(14),
                spacing=dp(6),
                size_hint_y=None,
                adaptive_height=True,
                md_bg_color=(0.93, 0.98, 0.94, 1),
                line_color=(0.72, 0.89, 0.76, 1),
                line_width=1.1,
                radius=[14],
                elevation=0,
                ripple_behavior=True,
                on_release=lambda inst: self.copy_to_clipboard(activ_key),
            )
            top_row = MDBoxLayout(orientation='horizontal', adaptive_height=True, spacing=dp(10))
            top_row.add_widget(MDIcon(icon='shield-check', theme_text_color='Custom', text_color=(0.04, 0.62, 0.24, 1), font_size='24sp', size_hint=(None, None), size=(dp(26), dp(26)), pos_hint={'center_y': 0.5}))
            top_row.add_widget(self._ui_wrap_label('Licence Activée', font_style='Subtitle1', bold=True, theme_color='Custom', text_color=(0.04, 0.56, 0.22, 1), min_h=22))
            top_row.add_widget(MDIcon(icon='content-copy', theme_text_color='Custom', text_color=(0.04, 0.56, 0.22, 1), font_size='18sp', size_hint=(None, None), size=(dp(20), dp(20)), pos_hint={'center_y': 0.5}))
            lic_card.add_widget(top_row)
            lic_card.add_widget(self._ui_wrap_label("Clé d'activation (appuyez pour copier) :", font_style='Caption', theme_color='Secondary', min_h=16))
            lic_card.add_widget(self._ui_wrap_label(activ_key, font_style='Caption', bold=True, theme_color='Primary', min_h=18, font_name='Roboto'))
        else:
            lic_card = MDCard(
                orientation='vertical',
                padding=dp(14),
                spacing=dp(6),
                size_hint_y=None,
                adaptive_height=True,
                md_bg_color=(1, 0.96, 0.90, 1),
                line_color=(0.94, 0.80, 0.62, 1),
                line_width=1.1,
                radius=[14],
                elevation=0,
                ripple_behavior=True,
                on_release=lambda inst: self.copy_to_clipboard(device_id),
            )
            top_row = MDBoxLayout(orientation='horizontal', adaptive_height=True, spacing=dp(10))
            top_row.add_widget(MDIcon(icon='shield-alert', theme_text_color='Custom', text_color=(0.88, 0.45, 0, 1), font_size='24sp', size_hint=(None, None), size=(dp(26), dp(26)), pos_hint={'center_y': 0.5}))
            top_row.add_widget(self._ui_wrap_label(f'Essai gratuit : {days_left} jour(s) restant(s)', font_style='Subtitle1', bold=True, theme_color='Custom', text_color=(0.85, 0.42, 0, 1), min_h=22))
            top_row.add_widget(MDIcon(icon='content-copy', theme_text_color='Custom', text_color=(0.85, 0.42, 0, 1), font_size='18sp', size_hint=(None, None), size=(dp(20), dp(20)), pos_hint={'center_y': 0.5}))
            lic_card.add_widget(top_row)
            lic_card.add_widget(self._ui_wrap_label("ID de l'appareil (appuyez pour copier) :", font_style='Caption', theme_color='Secondary', min_h=16))
            lic_card.add_widget(self._ui_wrap_label(device_id, font_style='Caption', bold=True, theme_color='Primary', min_h=18, font_name='Roboto'))
        content.add_widget(lic_card)

        if self._can_manage_servers():
            data = self.store.get('servers_config')
            servers = data.get('list', [])
            active_idx = data.get('active_index', 0)
            active_name = (
                servers[active_idx].get('name', 'Restaurant Principal')
                if servers and active_idx < len(servers)
                else 'Aucun'
            )
            store_card = _make_section_card()
            _add_card_header(store_card, 'store-cog', 'RESTAURANTS & SERVEURS')
            _add_action_row(
                store_card,
                'Gestion des Restaurants',
                self.fix_text(f'Actif : {active_name}'),
                'store',
                (0.09, 0.44, 0.84, 1),
                (0.94, 0.97, 1, 1),
                lambda x: [self.dialog.dismiss(), self.open_restaurants_manager()],
            )
            content.add_widget(store_card)

        update_card = MDCard(
            orientation='horizontal',
            padding=[dp(12), dp(10)],
            spacing=dp(12),
            size_hint_y=None,
            height=dp(62),
            radius=[14],
            elevation=0,
            md_bg_color=(0.92, 0.97, 0.97, 1),
            line_color=(0.76, 0.89, 0.89, 1),
            line_width=1,
            ripple_behavior=True,
            on_release=lambda x: [self.dialog.dismiss(), webbrowser.open('https://resto.magpro-soft.com/')],
        )
        update_card.add_widget(self._ui_icon_pill('cloud-download', (0.08, 0.55, 0.55, 0.14), (0.08, 0.55, 0.55, 1), size_dp=38, icon_size='22sp'))
        upd_txt = MDBoxLayout(orientation='vertical', size_hint_x=1, size_hint_y=None, adaptive_height=True, pos_hint={'center_y': 0.5}, spacing=dp(2))
        upd_txt.add_widget(self._ui_wrap_label("Mise à jour de l'application", font_style='Subtitle2', bold=True, theme_color='Primary', min_h=20))
        upd_txt.add_widget(self._ui_wrap_label(f'Version actuelle : {APP_VERSION} • © {COPYRIGHT_YEAR}', font_style='Caption', theme_color='Secondary', min_h=16))
        upd_txt.bind(height=lambda inst, val: setattr(update_card, 'height', max(dp(62), val + dp(20))))
        update_card.add_widget(upd_txt)
        update_card.add_widget(MDIcon(icon='open-in-new', theme_text_color='Hint', font_size='20sp', size_hint=(None, None), size=(dp(22), dp(22)), pos_hint={'center_y': 0.5}))
        content.add_widget(update_card)

        scroll_view.add_widget(content)
        wrapper.add_widget(scroll_view)
        wrapper.add_widget(self._ui_card_btn('FERMER', (0.92, 0.93, 0.95, 1), text_color=(0.35, 0.35, 0.4, 1), height=46, on_release=lambda x: self.dialog.dismiss()))

        self.dialog = MDDialog(
            title='Paramètres & Configuration',
            type='custom',
            content_cls=wrapper,
            radius=[18, 18, 18, 18],
            buttons=[],
            size_hint=(0.96, None),
        )
        self._fit_dialog(self.dialog)
        self.dialog.open()

    def open_restaurant_selector(self, instance=None):
        data = self.store.get('servers_config')
        servers = data.get('list', [])
        active_index = data.get('active_index', 0)
        if len(servers) <= 1:
            return

        content = MDBoxLayout(orientation='vertical', size_hint_y=None, height=min(dp(620), Window.height * 0.86), spacing=dp(8), padding=[0, dp(2), 0, 0])

        def trigger_refresh(x=None):
            if getattr(self, 'is_refreshing_stores', False):
                return
            self.is_refreshing_stores = True
            if hasattr(self, 'btn_refresh_resto'):
                self.btn_refresh_resto.disabled = True
            for idx, lbl in self.store_status_labels.items():
                lbl.text = 'Vérif...'
                lbl.theme_text_color = 'Hint'
                icon = self.store_status_icons.get(idx)
                if icon:
                    icon.icon = 'wifi-sync'
                    icon.text_color = (0.5, 0.5, 0.5, 1)
            threading.Thread(target=self._check_stores_connection_bg, args=(servers,), daemon=True).start()

        header_tools = MDCard(
            orientation='horizontal',
            size_hint=(1, None),
            height=dp(40),
            radius=[11],
            elevation=0,
            md_bg_color=(0.99, 0.95, 0.91, 1),
            line_color=(0.90, 0.78, 0.66, 1),
            line_width=1,
            padding=[dp(12), 0, dp(5), 0],
            spacing=dp(8),
        )
        header_tools.add_widget(MDLabel(text='Actualiser l’état des serveurs', font_style='Caption', bold=True, theme_text_color='Secondary', pos_hint={'center_y': 0.5}))
        self.btn_refresh_resto = self._ui_icon_pill(
            'refresh',
            (1, 0.92, 0.85, 1),
            (0.74, 0.20, 0.13, 1),
            on_release=trigger_refresh,
            size_dp=32,
            radius=9,
            icon_size='18sp',
        )
        header_tools.add_widget(self.btn_refresh_resto)
        content.add_widget(header_tools)

        scroll = MDScrollView(size_hint_y=1, bar_width=dp(3))
        list_layout = MDBoxLayout(orientation='vertical', adaptive_height=True, spacing=dp(7), padding=[dp(2), dp(2), dp(2), dp(4)])
        self.store_status_icons = {}
        self.store_status_labels = {}
        self.store_online_flags = {}

        indexed_servers = sorted(enumerate(servers), key=lambda item: str(item[1].get('name', '')).lower())
        for original_idx, srv in indexed_servers:
            is_active = original_idx == active_index
            card = MDCard(
                orientation='horizontal',
                padding=[dp(12), 0, dp(12), 0],
                spacing=dp(10),
                size_hint_y=None,
                height=dp(54),
                radius=[12],
                elevation=0,
                md_bg_color=(1, 0.94, 0.89, 1) if is_active else (0.985, 0.99, 1, 1),
                line_color=(0.74, 0.20, 0.13, 0.6) if is_active else (0.87, 0.89, 0.94, 1),
                line_width=1.3 if is_active else 1,
                ripple_behavior=True,
                on_release=lambda x, idx=original_idx: self._on_store_selected(idx),
            )
            pill = self._ui_icon_pill('wifi-sync', (0.92, 0.94, 0.97, 1), (0.5, 0.5, 0.5, 1), size_dp=34, radius=10, icon_size='19sp')
            self.store_status_icons[original_idx] = pill._ico
            self.store_online_flags[original_idx] = False
            card.add_widget(pill)

            card.add_widget(
                MDLabel(
                    text=self.fix_text(srv.get('name', 'Inconnu')),
                    bold=True,
                    font_style='Subtitle2',
                    font_size='14.5sp',
                    theme_text_color='Primary',
                    font_name='ArabicFont',
                    size_hint_x=1,
                    max_lines=1,
                    shorten=True,
                    shorten_from='right',
                    valign='middle',
                    pos_hint={'center_y': 0.5},
                )
            )
            lbl_status = MDLabel(
                text='Vérif...',
                font_style='Caption',
                font_size='12sp',
                bold=True,
                theme_text_color='Hint',
                halign='right',
                valign='middle',
                size_hint_x=None,
                width=dp(74),
                max_lines=1,
                pos_hint={'center_y': 0.5},
            )
            self.store_status_labels[original_idx] = lbl_status
            card.add_widget(lbl_status)

            if is_active:
                card.add_widget(MDIcon(icon='check-circle', theme_text_color='Custom', text_color=(0.74, 0.20, 0.13, 1), font_size='20sp', size_hint=(None, None), size=(dp(22), dp(22)), pos_hint={'center_y': 0.5}))
            list_layout.add_widget(card)

        scroll.add_widget(list_layout)
        content.add_widget(scroll)
        content.add_widget(self._ui_card_btn('ANNULER', (0.92, 0.93, 0.95, 1), text_color=(0.35, 0.35, 0.4, 1), height=44, on_release=lambda x: self.dialog_select_resto.dismiss()))

        self.dialog_select_resto = MDDialog(
            title='Choisir un restaurant',
            type='custom',
            content_cls=content,
            radius=[18, 18, 18, 18],
            buttons=[],
            size_hint=(0.95, None),
        )
        self._fit_dialog(self.dialog_select_resto, top_pad=14, side_pad=12, bottom_pad=12, spacer_top=4)
        self.dialog_select_resto.open()
        trigger_refresh()

    def _check_stores_connection_bg(self, servers):
        self.total_stores_to_check = len(servers)
        self.verified_stores_count = 0
        for index, srv in enumerate(servers):
            threading.Thread(target=self._fast_ping_thread, args=(index, srv), daemon=True).start()

        def _force_unlock(dt):
            self.is_refreshing_stores = False
            if hasattr(self, 'btn_refresh_resto'):
                self.btn_refresh_resto.disabled = False
            for idx, lbl in getattr(self, 'store_status_labels', {}).items():
                if lbl.text in ('Vérif...', 'Vérification...'):
                    self._update_store_status_ui(idx, False)

        self.force_unlock_event = Clock.schedule_once(_force_unlock, 3.5)

    def open_restaurants_manager(self):
        if getattr(self, 'dialog_restaurants', None):
            self.dialog_restaurants.dismiss()
        data = self.store.get('servers_config')
        servers = data.get('list', [])
        active_idx = data.get('active_index', 0)

        content = MDBoxLayout(
            orientation='vertical',
            spacing=dp(8),
            size_hint_y=None,
            height=min(dp(640), Window.height * 0.86),
            padding=[0, dp(2), 0, 0],
        )
        scroll = MDScrollView(size_hint_y=1, bar_width=dp(3))
        stores_layout = MDBoxLayout(
            orientation='vertical',
            adaptive_height=True,
            spacing=dp(7),
            padding=[dp(2), dp(2), dp(2), dp(4)],
        )

        self.mgr_status_icons = {}
        self.mgr_status_labels = {}

        def _select_resto(idx: int):
            if getattr(self, 'dialog_restaurants', None):
                self.dialog_restaurants.dismiss()
            cfg = self.store.get('servers_config')
            self.store.put('servers_config', list=cfg.get('list', []), active_index=idx)
            self.apply_active_server()
            self.notify('Restaurant actif mis à jour', 'success')

        for original_idx, srv in sorted(enumerate(servers), key=lambda item: str(item[1].get('name', '')).lower()):
            is_active = original_idx == active_idx
            card = MDCard(
                orientation='horizontal',
                size_hint_y=None,
                height=dp(54),
                padding=[dp(10), 0, dp(8), 0],
                spacing=dp(9),
                radius=[12],
                md_bg_color=(0.90, 0.97, 0.92, 1) if is_active else (0.985, 0.99, 1, 1),
                line_color=(0.04, 0.62, 0.25, 0.5) if is_active else (0.87, 0.89, 0.94, 1),
                line_width=1.2 if is_active else 1,
                elevation=0,
                ripple_behavior=True,
                on_release=lambda x, idx=original_idx: _select_resto(idx),
            )
            pill = self._ui_icon_pill('wifi-sync', (0.92, 0.94, 0.97, 1), (0.5, 0.5, 0.5, 1), size_dp=34, radius=10, icon_size='19sp')
            self.mgr_status_icons[original_idx] = pill._ico
            card.add_widget(pill)

            card.add_widget(
                MDLabel(
                    text=self.fix_text(srv.get('name', 'Restaurant')),
                    bold=True,
                    font_style='Subtitle2',
                    font_size='14.5sp',
                    theme_text_color='Primary',
                    font_name='ArabicFont',
                    size_hint_x=1,
                    max_lines=1,
                    shorten=True,
                    shorten_from='right',
                    valign='middle',
                    pos_hint={'center_y': 0.5},
                )
            )
            lbl_stat = MDLabel(
                text='Vérif...',
                font_style='Caption',
                font_size='12sp',
                bold=True,
                theme_text_color='Hint',
                halign='right',
                valign='middle',
                size_hint_x=None,
                width=dp(68),
                max_lines=1,
                pos_hint={'center_y': 0.5},
            )
            self.mgr_status_labels[original_idx] = lbl_stat
            card.add_widget(lbl_stat)

            if is_active:
                card.add_widget(MDIcon(icon='check-circle', theme_text_color='Custom', text_color=(0.04, 0.62, 0.25, 1), font_size='20sp', size_hint=(None, None), size=(dp(22), dp(22)), pos_hint={'center_y': 0.5}))

            card.add_widget(
                self._ui_icon_pill(
                    'pencil-outline',
                    (0.90, 0.95, 1, 1),
                    (0.09, 0.44, 0.84, 1),
                    on_release=lambda x, idx=original_idx: [self.dialog_restaurants.dismiss(), self.open_edit_server_dialog(idx)],
                    size_dp=34,
                    radius=10,
                    icon_size='18sp',
                )
            )
            stores_layout.add_widget(card)

        scroll.add_widget(stores_layout)
        content.add_widget(scroll)
        content.add_widget(
            self._ui_card_btn(
                'Ajouter un restaurant',
                (0.09, 0.44, 0.84, 1),
                icon='plus-circle-outline',
                height=44,
                elevation=1,
                on_release=lambda x: [self.dialog_restaurants.dismiss(), self.open_edit_server_dialog(None)],
            )
        )
        btns = MDBoxLayout(orientation='horizontal', spacing=dp(10), size_hint=(1, None), height=dp(42))
        btns.add_widget(self._ui_card_btn('RETOUR', (0.92, 0.93, 0.95, 1), text_color=(0.09, 0.44, 0.84, 1), size_hint_x=0.5, height=42, on_release=lambda x: [self.dialog_restaurants.dismiss(), self.open_ip_settings()]))
        btns.add_widget(self._ui_card_btn('FERMER', (0.92, 0.93, 0.95, 1), text_color=(0.35, 0.35, 0.4, 1), size_hint_x=0.5, height=42, on_release=lambda x: self.dialog_restaurants.dismiss()))
        content.add_widget(btns)

        self.dialog_restaurants = MDDialog(
            title='Mes Restaurants',
            type='custom',
            content_cls=content,
            radius=[18, 18, 18, 18],
            buttons=[],
            size_hint=(0.95, None),
        )
        self._fit_dialog(self.dialog_restaurants, top_pad=14, side_pad=12, bottom_pad=12, spacer_top=4)
        self.dialog_restaurants.open()

        def _ping_one(idx: int, srv: dict):
            urls = ApiClient.candidate_urls(srv.get('local_ip', ''), srv.get('ext_ip', ''), '/api/ping')
            hdrs = ApiClient.build_headers(pin=srv.get('pin', ''), extra={'Connection': 'close'})
            online = False
            for u in urls:
                try:
                    r = requests.get(u, headers=hdrs, timeout=1.5, verify=False)
                    if r.status_code == 200:
                        online = True
                        break
                except Exception:
                    continue

            def _apply(dt):
                if not getattr(self, 'dialog_restaurants', None) or not self.dialog_restaurants.parent:
                    return
                ic = self.mgr_status_icons.get(idx)
                lb = self.mgr_status_labels.get(idx)
                if ic and lb:
                    ic.theme_text_color = 'Custom'
                    if online:
                        ic.icon = 'wifi'
                        ic.text_color = (0.04, 0.62, 0.25, 1)
                        lb.text = 'En ligne'
                        lb.theme_text_color = 'Custom'
                        lb.text_color = (0.04, 0.62, 0.25, 1)
                    else:
                        ic.icon = 'wifi-off'
                        ic.text_color = (0.82, 0.14, 0.14, 1)
                        lb.text = 'Hors ligne'
                        lb.theme_text_color = 'Error'

            Clock.schedule_once(_apply, 0)

        for idx, srv in enumerate(servers):
            threading.Thread(target=_ping_one, args=(idx, srv), daemon=True).start()

    def open_edit_server_dialog(self, index):
        if getattr(self, 'dialog_edit_srv', None):
            self.dialog_edit_srv.dismiss()

        is_new = index is None
        srv_name, srv_local, srv_ext, srv_pin = '', '192.168.1.100', '', ''
        if not is_new:
            servers = self.store.get('servers_config').get('list', [])
            srv = servers[index]
            srv_name = srv.get('name', '')
            srv_local = srv.get('local_ip', '192.168.1.100')
            srv_ext = srv.get('ext_ip', '')
            srv_pin = srv.get('pin', '')

        wrapper = MDBoxLayout(
            orientation='vertical',
            spacing=dp(10),
            size_hint_y=None,
            height=min(dp(540), Window.height * 0.78),
            padding=[0, dp(2), 0, 0],
        )
        scroll = MDScrollView(size_hint_y=1, bar_width=dp(3))
        content = MDBoxLayout(orientation='vertical', spacing=dp(10), size_hint_y=None, adaptive_height=True, padding=[0, dp(2), dp(2), dp(6)])

        card_id = self._ui_section_card((1, 1, 1, 1), (0.88, 0.90, 0.94, 1), 'store-outline', 'Identité du Restaurant')
        self.field_srv_name = SmartTextField(text=srv_name, hint_text='Nom du restaurant *')
        card_id.add_widget(self.field_srv_name)
        content.add_widget(card_id)

        card_net = self._ui_section_card((0.96, 0.98, 1, 1), (0.82, 0.89, 0.97, 1), 'server-network', 'Connexion Réseau')
        self.field_srv_local = MDTextField(text=srv_local, hint_text='IP Locale (Wi-Fi)')
        self.field_srv_ext = MDTextField(text=srv_ext, hint_text='Domaine ou IP Externe')
        card_net.add_widget(self.field_srv_local)
        card_net.add_widget(self.field_srv_ext)
        content.add_widget(card_net)

        initial_has_ext = bool(srv_ext.strip())
        self.pin_container = MDBoxLayout(
            orientation='vertical',
            size_hint_y=None,
            height=dp(116) if initial_has_ext else 0,
            opacity=1 if initial_has_ext else 0,
            disabled=not initial_has_ext,
        )
        pin_card = self._ui_section_card((1, 0.97, 0.91, 1), (0.94, 0.82, 0.64, 1), 'shield-lock-outline', 'Sécurité Accès Externe', icon_color=(0.78, 0.45, 0.05, 1))
        self.field_srv_pin = MDTextField(
            text=srv_pin,
            hint_text='Code PIN du Serveur',
            password=True,
            size_hint_x=1,
            disabled=not initial_has_ext,
        )
        pin_card.add_widget(self.field_srv_pin)
        if initial_has_ext:
            self.pin_container.add_widget(pin_card)
        content.add_widget(self.pin_container)

        scroll.add_widget(content)
        wrapper.add_widget(scroll)

        def _check_ext_ip(inst, text):
            has_ext = bool(text.strip())
            if has_ext:
                if pin_card.parent is None:
                    self.pin_container.add_widget(pin_card)
                self.pin_container.disabled = False
                self.field_srv_pin.disabled = False
                if self.pin_container.height == 0:
                    Animation.cancel_all(self.pin_container)
                    Animation(height=dp(116), opacity=1, d=0.2).start(self.pin_container)
            else:
                self.field_srv_pin.disabled = True
                self.pin_container.disabled = True
                self.field_srv_pin.text = ''
                if self.pin_container.height > 0:
                    Animation.cancel_all(self.pin_container)
                    anim = Animation(height=0, opacity=0, d=0.18)

                    def _remove_pin_card(*args):
                        if not self.field_srv_ext.text.strip() and pin_card.parent is self.pin_container:
                            self.pin_container.remove_widget(pin_card)

                    anim.bind(on_complete=_remove_pin_card)
                    anim.start(self.pin_container)
                elif pin_card.parent is self.pin_container:
                    self.pin_container.remove_widget(pin_card)

        self.field_srv_ext.bind(text=_check_ext_ip)

        btns = MDBoxLayout(orientation='horizontal', spacing=dp(8), size_hint=(1, None), height=dp(48))
        btns.add_widget(
            self._ui_card_btn(
                'ANNULER',
                (0.92, 0.93, 0.95, 1),
                text_color=(0.35, 0.35, 0.4, 1),
                size_hint_x=0.38 if not is_new else 0.40,
                on_release=lambda x: [self.dialog_edit_srv.dismiss(), self.open_restaurants_manager()],
            )
        )
        if not is_new:
            btns.add_widget(
                self._ui_icon_pill(
                    'trash-can-outline',
                    (1, 0.92, 0.92, 1),
                    (0.82, 0.12, 0.12, 1),
                    on_release=lambda x: self.delete_server_config(index),
                    border_color=(0.94, 0.74, 0.74, 1),
                    size_dp=48,
                    radius=12,
                )
            )
        btns.add_widget(
            self._ui_card_btn(
                'ENREGISTRER',
                (0.0, 0.62, 0.25, 1),
                icon='check-circle-outline',
                size_hint_x=0.62 if not is_new else 0.60,
                elevation=1,
                on_release=lambda x: self.save_server_config(index),
            )
        )
        wrapper.add_widget(btns)

        self.dialog_edit_srv = MDDialog(
            title='Nouveau Restaurant' if is_new else f'Modifier : {self.fix_text(srv_name)}',
            type='custom',
            content_cls=wrapper,
            size_hint=(0.94, None),
            radius=[18, 18, 18, 18],
            buttons=[],
        )
        self._fit_dialog(self.dialog_edit_srv)
        self.dialog_edit_srv.open()
        Clock.schedule_once(lambda dt: setattr(self.field_srv_name, 'focus', True), 0.3)

    def save_server_config(self, index):
        name = self.field_srv_name.get_value().strip()
        local_ip = self.field_srv_local.text.strip()
        ext_ip = self.field_srv_ext.text.strip()
        pin = self.field_srv_pin.text.strip()
        if not name:
            self.notify('Le nom du restaurant est obligatoire', 'error')
            return
        if not local_ip and not ext_ip:
            self.notify('Veuillez saisir au moins une adresse IP ou un domaine', 'error')
            return
        new_srv = {'name': name, 'local_ip': local_ip, 'ext_ip': ext_ip, 'pin': pin}
        data = self.store.get('servers_config')
        servers = list(data.get('list', []))
        if index is None:
            servers.append(new_srv)
            idx_to_select = len(servers) - 1
        else:
            servers[index] = new_srv
            idx_to_select = data.get('active_index', 0)
        self.store.put('servers_config', list=servers, active_index=idx_to_select)
        self.apply_active_server()
        self.notify('Configuration sauvegardée', 'success')
        self.dialog_edit_srv.dismiss()
        self.open_restaurants_manager()

    def delete_server_config(self, index: int):
        data = self.store.get('servers_config')
        servers = list(data.get('list', []))
        active_idx = data.get('active_index', 0)
        if len(servers) <= 1:
            self.notify('Impossible de supprimer le seul restaurant', 'error')
            return
        del servers[index]
        if active_idx == index:
            active_idx = 0
        elif active_idx > index:
            active_idx -= 1
        self.store.put('servers_config', list=servers, active_index=active_idx)
        self.apply_active_server()
        self.notify('Restaurant supprimé', 'success')
        self.dialog_edit_srv.dismiss()
        self.open_restaurants_manager()

    def _build_dashboard_screen(self):
        screen = MDScreen(name='dashboard')
        screen.md_bg_color = (0.91, 0.94, 0.98, 1)
        layout = MDBoxLayout(orientation='vertical')

        self.dash_toolbar = MDCard(
            orientation='vertical',
            size_hint=(1, None),
            height=dp(106),
            radius=[0, 0, 20, 20],
            elevation=3,
            md_bg_color=(0.05, 0.32, 0.76, 1),
            padding=[dp(12), dp(8), dp(12), dp(10)],
            spacing=dp(8),
        )

        top_bar = MDBoxLayout(
            orientation='horizontal',
            size_hint=(1, None),
            height=dp(42),
            spacing=dp(8),
        )

        btn_history = MDCard(
            orientation='horizontal',
            size_hint_y=None,
            height=dp(40),
            adaptive_width=True,
            radius=[20],
            elevation=0,
            md_bg_color=(1, 1, 1, 0.18),
            line_color=(1, 1, 1, 0.28),
            line_width=1,
            ripple_behavior=True,
            padding=[dp(12), 0, dp(14), 0],
            spacing=dp(6),
            pos_hint={'center_y': 0.5},
            on_release=lambda x: self.show_pending_dialog(),
        )
        btn_history.add_widget(MDIcon(icon='history', font_size='20sp', size_hint=(None, None), size=(dp(22), dp(22)), halign='center', valign='middle', pos_hint={'center_y': 0.5}, theme_text_color='Custom', text_color=(1, 1, 1, 1)))
        btn_history.add_widget(MDLabel(text='HISTORIQUE', bold=True, font_size='12sp', theme_text_color='Custom', text_color=(1, 1, 1, 1), adaptive_width=True, valign='middle', pos_hint={'center_y': 0.5}))
        top_bar.add_widget(btn_history)

        top_bar.add_widget(MDBoxLayout())

        actions_hdr = MDBoxLayout(orientation='horizontal', adaptive_width=True, spacing=dp(6), pos_hint={'center_y': 0.5})
        actions_hdr.add_widget(self._ui_icon_pill('logout', (0.86, 0.16, 0.18, 1), (1, 1, 1, 1), on_release=lambda x: self.confirm_logout(), size_dp=38, radius=19, icon_size='20sp', border_color=(1, 1, 1, 0.30)))
        top_bar.add_widget(actions_hdr)
        self.dash_toolbar.add_widget(top_bar)

        store_banner = MDCard(
            orientation='horizontal',
            size_hint=(1, None),
            height=dp(38),
            radius=[12],
            elevation=0,
            md_bg_color=(1, 1, 1, 0.07),
            line_color=(1, 1, 1, 0.15),
            line_width=1,
            padding=[dp(10), 0, dp(10), 0],
            spacing=dp(8),
        )
        store_icon_badge = self._ui_icon_pill(
            'silverware-variant',
            (1, 1, 1, 0.14),
            (1, 1, 1, 1),
            size_dp=26,
            radius=13,
            icon_size='16sp',
        )
        self.lbl_dash_store_name = MDLabel(
            text=APP_NAME,
            bold=True,
            font_size='14.5sp',
            font_name='ArabicFont',
            theme_text_color='Custom',
            text_color=(1, 1, 1, 1),
            halign='center',
            valign='middle',
            max_lines=1,
            shorten=False,
            shorten_from='right',
            size_hint=(None, None),
            height=dp(24),
            pos_hint={'center_y': 0.5},
        )

        def _sync_store_banner_fit(*_):
            if store_banner.width <= 0:
                return
            pad_x = dp(20)
            ico_w = store_icon_badge.width + store_banner.spacing
            max_lbl_w = max(dp(20), store_banner.width - pad_x - ico_w)
            self.lbl_dash_store_name.text_size = (None, None)
            self.lbl_dash_store_name.texture_update()
            nat_w, nat_h = self.lbl_dash_store_name.texture_size
            self.lbl_dash_store_name.height = max(dp(22), nat_h)
            if nat_w > max_lbl_w:
                self.lbl_dash_store_name.width = max_lbl_w
                self.lbl_dash_store_name.text_size = (max_lbl_w, None)
                self.lbl_dash_store_name.shorten = True
            else:
                self.lbl_dash_store_name.width = nat_w
                self.lbl_dash_store_name.text_size = (None, None)
                self.lbl_dash_store_name.shorten = False

        store_banner.bind(width=_sync_store_banner_fit)
        self.lbl_dash_store_name.bind(text=_sync_store_banner_fit)
        Clock.schedule_once(_sync_store_banner_fit, 0)

        store_banner.add_widget(MDBoxLayout())
        store_banner.add_widget(store_icon_badge)
        store_banner.add_widget(self.lbl_dash_store_name)
        store_banner.add_widget(MDBoxLayout())
        self.dash_toolbar.add_widget(store_banner)

        layout.add_widget(self.dash_toolbar)
        scroll = MDScrollView()
        self.main_dash_content = MDBoxLayout(orientation='vertical', adaptive_height=True, spacing=dp(16), padding=dp(14))
        self.buttons_container = MDBoxLayout(orientation='vertical', adaptive_height=True, spacing=dp(16))
        self.main_dash_content.add_widget(self.buttons_container)

        self.stats_card_container = MDCard(
            orientation='vertical',
            size_hint_y=None,
            adaptive_height=True,
            padding=dp(15),
            radius=[20],
            elevation=2,
            md_bg_color=(0.95, 0.94, 0.99, 1),
        )
        self.main_dash_content.add_widget(self.stats_card_container)
        scroll.add_widget(self.main_dash_content)
        layout.add_widget(scroll)
        screen.add_widget(layout)
        return screen

    def _create_dash_btn(self, icon: str, text: str, bg_color, icon_color, action):
        card = MDCard(
            orientation='vertical',
            padding=[dp(8), dp(12), dp(8), dp(10)],
            spacing=dp(8),
            radius=[16],
            ripple_behavior=True,
            on_release=action,
            md_bg_color=bg_color,
            line_color=(0, 0, 0, 0.06),
            line_width=1,
            elevation=1,
            size_hint_y=None,
            height=dp(106),
        )
        badge = self._ui_icon_pill(icon, (1, 1, 1, 0.85), icon_color, size_dp=50, radius=25, icon_size='30sp')
        badge.pos_hint = {'center_x': 0.5}
        card.add_widget(badge)
        lbl = MDLabel(
            text=text,
            halign='center',
            valign='middle',
            bold=True,
            font_size='12.5sp',
            theme_text_color='Custom',
            text_color=(0.15, 0.17, 0.22, 1),
            size_hint=(1, None),
            height=dp(26),
            max_lines=1,
            shorten=False,
        )

        def _fit_dash_label(*_):
            if card.width <= 0:
                return
            max_w = max(dp(20), card.width - dp(16))
            cur_sp = 12.5
            min_sp = 9.5
            lbl.shorten = False
            lbl.text_size = (None, None)
            lbl.font_size = f'{cur_sp}sp'
            lbl.texture_update()
            while lbl.texture_size[0] > max_w and cur_sp > min_sp:
                cur_sp = max(min_sp, cur_sp - 0.5)
                lbl.font_size = f'{cur_sp}sp'
                lbl.texture_update()
            lbl.text_size = (max_w, dp(26))
            if lbl.texture_size[0] > max_w:
                lbl.shorten = True
                lbl.shorten_from = 'right'

        card.bind(width=_fit_dash_label)
        Clock.schedule_once(_fit_dash_label, 0)
        card.add_widget(lbl)
        return card

    def update_dashboard_layout(self):
        if not getattr(self, 'buttons_container', None) or not getattr(self, 'stats_card_container', None):
            return
        if not self.is_admin_mode:
            return
        if getattr(self, '_updating_dashboard_ui', False):
            return
        self._updating_dashboard_ui = True
        try:
            self.buttons_container.clear_widgets()

            c_pr = ((1.0, 0.96, 0.84, 1), (0.72, 0.55, 0.0, 1))
            c_mn = ((0.95, 0.86, 0.96, 1), (0.60, 0.0, 0.42, 1))
            c_cl = ((0.86, 0.95, 1.0, 1), (0.0, 0.55, 0.78, 1))
            c_fo = ((0.96, 0.93, 0.90, 1), (0.58, 0.38, 0.2, 1))
            c_de = ((0.99, 0.88, 0.88, 1), (0.8, 0.05, 0.05, 1))

            ops_card = MDCard(
                orientation='vertical',
                padding=[dp(12), dp(12)],
                spacing=dp(10),
                radius=[20],
                md_bg_color=(0.99, 0.995, 1.0, 1),
                line_color=(0.78, 0.86, 0.96, 1),
                line_width=1.1,
                elevation=2,
                size_hint_y=None,
                adaptive_height=True,
            )

            grid = MDGridLayout(cols=2, spacing=dp(10), adaptive_height=True)
            grid.add_widget(self._create_dash_btn('database-edit', 'PRODUITS', c_pr[0], c_pr[1], lambda x: self.open_manage_products_screen()))
            grid.add_widget(self._create_dash_btn('book-open-page-variant', 'MENU', c_mn[0], c_mn[1], self.open_menu_browser))
            grid.add_widget(self._create_dash_btn('account-group', 'CLIENTS', c_cl[0], c_cl[1], lambda x: self.open_entity_manager('account')))
            grid.add_widget(self._create_dash_btn('truck-delivery', 'FOURNISSEURS', c_fo[0], c_fo[1], lambda x: self.open_entity_manager('supplier')))
            ops_card.add_widget(grid)
            ops_card.add_widget(self._create_dash_btn('cash-minus', 'DÉPENSES / CHARGES', c_de[0], c_de[1], lambda x: self.open_add_expense_dialog()))

            self.buttons_container.add_widget(ops_card)

            self.stats_card_container.clear_widgets()
            self.stats_card_container.md_bg_color = (0.95, 0.94, 0.99, 1)
            self.stats_card_container.elevation = 2
            self.stats_card_container.line_color = (0.80, 0.78, 0.93, 1)
            self.stats_card_container.line_width = 1.2
            self.stats_card_container.radius = [20]
            self.stats_card_container.size_hint_y = None
            self.stats_card_container.adaptive_height = True
            self.stats_card_container.padding = dp(14)
            self.stats_card_container.spacing = dp(11)

            header_box = MDBoxLayout(orientation='vertical', size_hint_y=None, adaptive_height=True, spacing=dp(10))
            title_row = MDBoxLayout(orientation='horizontal', size_hint_y=None, adaptive_height=True, spacing=dp(8))
            title_row.add_widget(
                self._ui_icon_pill(
                    'chart-areaspline',
                    (0.36, 0.24, 0.76, 1),
                    (1, 1, 1, 1),
                    size_dp=34,
                    radius=11,
                    icon_size='19sp',
                )
            )
            self.lbl_dashboard_date = self._ui_wrap_label(
                "Tableau de Bord (Aujourd'hui)",
                font_style='Subtitle1',
                halign='left',
                bold=True,
                theme_color='Custom',
                text_color=(0.14, 0.12, 0.30, 1),
                min_h=24,
            )
            self.lbl_dashboard_date.font_size = '16sp'
            self.lbl_dashboard_date.pos_hint = {'center_y': 0.5}
            title_row.add_widget(self.lbl_dashboard_date)
            header_box.add_widget(title_row)

            tabs_container, self.dash_period_btns = self._ui_period_tabs(
                on_filter=self.filter_admin_stats,
                on_calendar=self.open_admin_stats_date_picker,
                include_all_time=True,
                include_year=True,
            )
            tabs_container.md_bg_color = (1, 1, 1, 0.92)
            tabs_container.line_color = (0.82, 0.80, 0.93, 1)
            header_box.add_widget(tabs_container)
            self.stats_card_container.add_widget(header_box)

            def _make_pdf_pill(box_dp: float = 30, icon_sp: str = '19sp', radius_dp: float = 9):
                pill = MDCard(
                    size_hint=(None, None),
                    size=(dp(box_dp), dp(box_dp)),
                    radius=[dp(radius_dp)],
                    elevation=1,
                    md_bg_color=(1, 0.94, 0.94, 1),
                    line_color=(0.90, 0.66, 0.66, 1),
                    line_width=1,
                    pos_hint={'center_y': 0.5},
                )
                fl = MDFloatLayout()
                fl.add_widget(
                    MDIcon(
                        icon='file-pdf-box',
                        theme_text_color='Custom',
                        text_color=(0.82, 0.14, 0.14, 1),
                        font_size=icon_sp,
                        size_hint=(None, None),
                        size=(dp(box_dp * 0.72), dp(box_dp * 0.72)),
                        halign='center',
                        valign='middle',
                        pos_hint={'center_x': 0.5, 'center_y': 0.5},
                    )
                )
                pill.add_widget(fl)
                return pill

            hero_caisse = MDCard(
                orientation='vertical',
                padding=[dp(12), dp(9)],
                spacing=dp(4),
                radius=[16],
                md_bg_color=(0.88, 0.98, 0.91, 1),
                line_color=(0.04, 0.58, 0.22, 0.36),
                line_width=1.2,
                elevation=0,
                size_hint_y=None,
                adaptive_height=True,
                ripple_behavior=True,
                on_release=lambda x: self.download_report_mobile('net_caisse'),
            )

            hero_top = MDBoxLayout(orientation='horizontal', size_hint_y=None, height=dp(32), spacing=dp(8))
            hero_top.add_widget(self._ui_icon_pill('cash-multiple', (1, 1, 1, 0.96), (0.04, 0.58, 0.22, 1), size_dp=30, radius=15, icon_size='18sp'))
            hero_top.add_widget(
                MDLabel(
                    text='TOTAL EN CAISSE',
                    font_size='13.5sp',
                    bold=True,
                    theme_text_color='Custom',
                    text_color=(0.04, 0.44, 0.17, 1),
                    valign='middle',
                    pos_hint={'center_y': 0.5},
                )
            )
            hero_top.add_widget(_make_pdf_pill(box_dp=32, icon_sp='20sp', radius_dp=9))
            hero_caisse.add_widget(hero_top)

            self.lbl_caisse = MDLabel(
                text='0,00 DA',
                font_style='H5',
                font_size='24sp',
                bold=True,
                halign='center',
                valign='middle',
                theme_text_color='Custom',
                text_color=(0.03, 0.50, 0.18, 1),
                size_hint_y=None,
                height=dp(32),
                max_lines=1,
            )
            hero_caisse.add_widget(self.lbl_caisse)

            hero_sub_pill = MDCard(
                orientation='horizontal',
                size_hint=(1, None),
                height=dp(22),
                radius=[7],
                elevation=0,
                md_bg_color=(1, 1, 1, 0.68),
                line_color=(0.04, 0.58, 0.22, 0.16),
                line_width=1,
                padding=[dp(8), 0],
            )
            hero_sub = MDLabel(
                text='Ventes payées + Versements - Dépenses',
                font_size='11sp',
                bold=True,
                halign='center',
                valign='middle',
                theme_text_color='Custom',
                text_color=(0.14, 0.38, 0.22, 1),
                max_lines=1,
                shorten=False,
            )

            def _fit_hero_sub(*_):
                if hero_sub_pill.width <= 0:
                    return
                mw = max(dp(40), hero_sub_pill.width - dp(16))
                sp = 11.0
                hero_sub.shorten = False
                hero_sub.text_size = (None, None)
                hero_sub.font_size = f'{sp}sp'
                hero_sub.texture_update()
                while hero_sub.texture_size[0] > mw and sp > 8.5:
                    sp = max(8.5, sp - 0.5)
                    hero_sub.font_size = f'{sp}sp'
                    hero_sub.texture_update()
                hero_sub.text_size = (mw, None)
                if hero_sub.texture_size[0] > mw:
                    hero_sub.shorten = True

            hero_sub_pill.bind(width=_fit_hero_sub)
            Clock.schedule_once(_fit_hero_sub, 0)
            hero_sub_pill.add_widget(hero_sub)
            hero_caisse.add_widget(hero_sub_pill)
            self.stats_card_container.add_widget(hero_caisse)

            stats_grid = MDGridLayout(cols=2, spacing=dp(10), adaptive_height=True)

            def _stat_card(icon, title, attr_name, color_bg, color_icon, on_tap=None, has_pdf: bool = False):
                c = MDCard(
                    orientation='vertical',
                    padding=[dp(10), dp(9)],
                    spacing=dp(6),
                    radius=[15],
                    md_bg_color=color_bg,
                    line_color=(color_icon[0], color_icon[1], color_icon[2], 0.26),
                    line_width=1,
                    elevation=0,
                    size_hint_y=None,
                    height=dp(96),
                    ripple_behavior=bool(on_tap),
                )
                if on_tap:
                    c.bind(on_release=on_tap)
                top = MDBoxLayout(orientation='horizontal', size_hint_y=None, height=dp(32), spacing=dp(6))
                top.add_widget(self._ui_icon_pill(icon, (1, 1, 1, 0.94), color_icon, size_dp=26, radius=13, icon_size='15sp'))
                lbl_t = self._ui_wrap_label(
                    title,
                    font_style='Caption',
                    halign='left',
                    bold=True,
                    theme_color='Custom',
                    text_color=(0.22, 0.25, 0.32, 1),
                    min_h=16,
                )
                lbl_t.font_size = '11.5sp'
                lbl_t.max_lines = 2
                lbl_t.pos_hint = {'center_y': 0.5}
                top.add_widget(lbl_t)
                if has_pdf:
                    top.add_widget(_make_pdf_pill(box_dp=28, icon_sp='18sp', radius_dp=8))
                val_lbl = MDLabel(
                    text='0,00 DA',
                    halign='center',
                    valign='middle',
                    font_style='Subtitle1',
                    font_size='16.5sp',
                    bold=True,
                    theme_text_color='Custom',
                    text_color=(0.1, 0.12, 0.16, 1),
                    max_lines=1,
                )
                setattr(self, attr_name, val_lbl)
                c.add_widget(top)
                c.add_widget(val_lbl)
                return c

            stats_grid.add_widget(_stat_card('check-decagram', 'Ventes Payées', 'lbl_ventes_payees', (0.93, 0.97, 1.0, 1), (0.09, 0.44, 0.84, 1), on_tap=lambda x: self.download_report_mobile('ventes_payees'), has_pdf=True))
            stats_grid.add_widget(_stat_card('clock-outline', 'Dettes Ventes', 'lbl_dettes_ventes', (1.0, 0.94, 0.94, 1), (0.82, 0.12, 0.12, 1), on_tap=lambda x: self.download_report_mobile('dettes_ventes'), has_pdf=True))
            stats_grid.add_widget(_stat_card('chart-line-variant', 'Bénéfice Net', 'lbl_total_profit', (0.92, 0.99, 0.96, 1), (0.04, 0.56, 0.35, 1)))
            stats_grid.add_widget(_stat_card('cash-remove', 'Dépenses', 'lbl_total_depenses', (1.0, 0.96, 0.90, 1), (0.88, 0.42, 0, 1)))
            stats_grid.add_widget(_stat_card('account-cash', 'Créances Clients', 'lbl_total_creance', (0.97, 0.94, 1.0, 1), (0.52, 0.12, 0.68, 1)))
            stats_grid.add_widget(_stat_card('truck-fast', 'Dettes Fournisseurs', 'lbl_total_dette', (1.0, 0.93, 0.94, 1), (0.8, 0.12, 0.16, 1)))
            self.stats_card_container.add_widget(stats_grid)

            self.filter_admin_stats('auj')
        finally:
            self._updating_dashboard_ui = False

    def open_admin_stats_date_picker(self, instance):
        date_dialog = MDDatePicker(mode='range')
        date_dialog.bind(on_save=lambda inst, val, dr: self.filter_admin_stats('custom', dr[0], dr[-1]) if dr else self.filter_admin_stats('custom', val, val))
        date_dialog.open()

    def filter_admin_stats(self, filter_type=None, specific_start=None, specific_end=None):
        if not self.is_admin_mode:
            return
        today = datetime.now().date()
        start_d, end_d = today, today
        cal_lbl = 'CAL'
        active_k = filter_type or 'auj'

        if filter_type == 'custom' and specific_start:
            start_d, end_d = specific_start, (specific_end or specific_start)
            cal_lbl = start_d.strftime('%d/%m') if start_d == end_d else 'CAL'
            if getattr(self, 'lbl_dashboard_date', None):
                self.lbl_dashboard_date.text = (
                    f"Tableau de Bord ({start_d.strftime('%d/%m')} - {end_d.strftime('%d/%m')})"
                    if start_d != end_d
                    else f"Tableau de Bord ({start_d.strftime('%d/%m/%Y')})"
                )
        elif filter_type == 'hier':
            start_d = end_d = today - timedelta(days=1)
            if getattr(self, 'lbl_dashboard_date', None):
                self.lbl_dashboard_date.text = 'Tableau de Bord (Hier)'
        elif filter_type == 'semaine':
            start_d = today - timedelta(days=(today.weekday() + 2) % 7)
            if getattr(self, 'lbl_dashboard_date', None):
                self.lbl_dashboard_date.text = 'Tableau de Bord (Cette semaine)'
        elif filter_type == 'mois':
            start_d = today.replace(day=1)
            if getattr(self, 'lbl_dashboard_date', None):
                self.lbl_dashboard_date.text = 'Tableau de Bord (Ce mois)'
        elif filter_type == 'annee':
            start_d = today.replace(month=1, day=1)
            if getattr(self, 'lbl_dashboard_date', None):
                self.lbl_dashboard_date.text = f'Tableau de Bord (Année {today.year})'
        elif filter_type == 'tout':
            start_d = datetime.strptime('2000-01-01', '%Y-%m-%d').date()
            if getattr(self, 'lbl_dashboard_date', None):
                self.lbl_dashboard_date.text = 'Tableau de Bord (Tout le temps)'
        else:
            active_k = 'auj'
            if getattr(self, 'lbl_dashboard_date', None):
                self.lbl_dashboard_date.text = "Tableau de Bord (Aujourd'hui)"

        if getattr(self, 'dash_period_btns', None):
            self._activate_period_tab(self.dash_period_btns, active_k, cal_lbl)

        self.admin_start_date = str(start_d)
        self.admin_end_date = str(end_d)
        self.fetch_admin_stats(show_notification=False)

    def start_admin_auto_refresh(self):
        self.stop_admin_auto_refresh()
        self.fetch_admin_stats(show_notification=False)
        self._admin_refresh_event = Clock.schedule_interval(self._auto_admin_refresh_cb, ADMIN_REFRESH_INTERVAL)

    def stop_admin_auto_refresh(self):
        if self._admin_refresh_event:
            self._admin_refresh_event.cancel()
            self._admin_refresh_event = None

    def _auto_admin_refresh_cb(self, dt):
        if self.sm.current == 'dashboard' and self.is_admin_mode and self.is_server_reachable:
            self.fetch_admin_stats(show_notification=False)

    def fetch_admin_stats(self, show_notification: bool = False):
        if not self.is_server_reachable or not self.is_admin_mode:
            return
        if show_notification:
            self.notify('Actualisation des statistiques...', 'info')
        today_str = datetime.now().strftime('%Y-%m-%d')
        s_date = getattr(self, 'admin_start_date', None) or today_str
        e_date = getattr(self, 'admin_end_date', None) or today_str
        UrlRequest(
            f'{self.api_base}/api/admin_stats?start_date={s_date}&end_date={e_date}',
            method='GET',
            on_success=lambda r, res: self._apply_admin_stats(r, res, show_notification),
            on_failure=lambda r, e: self.notify('Erreur réseau', 'warning') if show_notification else None,
            timeout=12,
        )

    @mainthread
    def _apply_admin_stats(self, req, result, show_notification: bool = False):
        if not isinstance(result, dict) or result.get('status') != 'success':
            return
        data = result.get('data', {})
        caisse = FinancialEngine.to_decimal(data.get('total_caisse', 0))
        v_payees = FinancialEngine.to_decimal(data.get('ventes_payees', 0))
        d_ventes = FinancialEngine.to_decimal(data.get('dettes_ventes', 0))
        profit = FinancialEngine.to_decimal(data.get('profit_total', 0))
        depenses = FinancialEngine.to_decimal(data.get('depenses', 0))
        cust_debts = FinancialEngine.to_decimal(data.get('customer_debts', 0))
        supp_debts = FinancialEngine.to_decimal(data.get('supplier_debts', 0))

        self._latest_admin_stats = {
            'total_caisse': f'{caisse:.2f}',
            'ventes_payees': f'{v_payees:.2f}',
            'dettes_ventes': f'{d_ventes:.2f}',
            'profit_total': f'{profit:.2f}',
            'depenses': f'{depenses:.2f}',
            'customer_debts': f'{cust_debts:.2f}',
            'supplier_debts': f'{supp_debts:.2f}',
        }

        if getattr(self, 'lbl_caisse', None):
            self.lbl_caisse.text = FinancialEngine.format_money(caisse)
        if getattr(self, 'lbl_ventes_payees', None):
            self.lbl_ventes_payees.text = FinancialEngine.format_money(v_payees)
        if getattr(self, 'lbl_dettes_ventes', None):
            self.lbl_dettes_ventes.text = FinancialEngine.format_money(d_ventes)
        if getattr(self, 'lbl_total_profit', None):
            sign = '+ ' if profit > 0 else '- ' if profit < 0 else ''
            self.lbl_total_profit.text = f'{sign}{FinancialEngine.format_money(abs(profit))}'
            self.lbl_total_profit.text_color = (0.04, 0.58, 0.22, 1) if profit >= 0 else (0.82, 0.12, 0.12, 1)
        if getattr(self, 'lbl_total_depenses', None):
            self.lbl_total_depenses.text = FinancialEngine.format_money(depenses)
        if getattr(self, 'lbl_total_creance', None):
            self.lbl_total_creance.text = FinancialEngine.format_money(cust_debts)
        if getattr(self, 'lbl_total_dette', None):
            self.lbl_total_dette.text = FinancialEngine.format_money(supp_debts)
        if show_notification:
            self.notify('Statistiques mises à jour', 'success')

    def _pick_product_image_from_device(self, source_mode: str, on_picked):
        import io
        from PIL import Image, ImageOps

        cache_dir = self.image_cache.cache_dir if getattr(self, 'image_cache', None) else os.path.join(self.data_dir, 'image_cache')
        os.makedirs(cache_dir, exist_ok=True)
        out_path = os.path.join(cache_dir, f'tmp_pick_{int(time.time() * 1000)}_{random.randint(100, 999)}.jpg')

        def _process_and_finish(raw_bytes=None, src_file: str = ''):
            try:
                if raw_bytes is not None:
                    src_obj = io.BytesIO(raw_bytes)
                elif src_file and os.path.exists(src_file) and os.path.getsize(src_file) > 0:
                    src_obj = src_file
                else:
                    Clock.schedule_once(lambda dt: self.notify("Impossible de lire l'image sélectionnée.", 'error'), 0)
                    return

                with Image.open(src_obj) as im:
                    im = ImageOps.exif_transpose(im)
                    if im.mode in ('RGBA', 'P', 'LA'):
                        if im.mode == 'P':
                            im = im.convert('RGBA')
                        bg = Image.new('RGB', im.size, (255, 255, 255))
                        if im.mode in ('RGBA', 'LA'):
                            bg.paste(im, mask=im.split()[-1])
                        else:
                            bg.paste(im)
                        im = bg
                    elif im.mode != 'RGB':
                        im = im.convert('RGB')
                    im.thumbnail((1024, 1024), Image.Resampling.LANCZOS)
                    im.save(out_path, format='JPEG', quality=85, optimize=True)

                Clock.schedule_once(lambda dt: on_picked(out_path), 0)
            except Exception as exc:
                Clock.schedule_once(lambda dt, e=exc: self.notify(f'Image invalide : {e}', 'error'), 0)

        if platform == 'android':
            try:
                from android import activity as android_activity
                from jnius import autoclass, cast

                Intent = autoclass('android.content.Intent')
                StringCls = autoclass('java.lang.String')
                act = PythonActivity.mActivity if PythonActivity is not None else autoclass('org.kivy.android.PythonActivity').mActivity
                if act is None:
                    self.notify('Activité Android indisponible.', 'error')
                    return

                def _read_uri_bytes(uri_obj) -> bytes:
                    resolver = act.getContentResolver()
                    stream = resolver.openInputStream(uri_obj)
                    if stream is None:
                        return b''
                    try:
                        baos = autoclass('java.io.ByteArrayOutputStream')()
                        buf = autoclass('java.lang.reflect.Array').newInstance(autoclass('java.lang.Byte').TYPE, 16384)
                        while True:
                            n = stream.read(buf)
                            if n <= 0:
                                break
                            baos.write(buf, 0, n)
                        return bytes(baos.toByteArray())
                    finally:
                        try:
                            stream.close()
                        except Exception:
                            pass

                if source_mode == 'camera':
                    def _launch_camera():
                        try:
                            version_cls = autoclass('android.os.Build$VERSION')
                            MediaStore = autoclass('android.provider.MediaStore')
                            req_id = 7402
                            state = {'uri': None, 'file_path': ''}

                            if version_cls.SDK_INT >= 29:
                                MediaImages = autoclass('android.provider.MediaStore$Images$Media')
                                MediaColumns = autoclass('android.provider.MediaStore$MediaColumns')
                                ContentValues = autoclass('android.content.ContentValues')
                                Environment = autoclass('android.os.Environment')
                                vals = ContentValues()
                                vals.put(MediaColumns.DISPLAY_NAME, f'magpro_cam_{int(time.time())}.jpg')
                                vals.put(MediaColumns.MIME_TYPE, 'image/jpeg')
                                vals.put(MediaColumns.RELATIVE_PATH, f'{Environment.DIRECTORY_PICTURES}/MagPro_Tmp')
                                cam_uri = act.getContentResolver().insert(MediaImages.EXTERNAL_CONTENT_URI, vals)
                                if cam_uri is None:
                                    self.notify("Impossible d'ouvrir l'appareil photo.", 'error')
                                    return
                                state['uri'] = cam_uri
                            else:
                                strict = autoclass('android.os.StrictMode')
                                strict.setVmPolicy(autoclass('android.os.StrictMode$VmPolicy$Builder')().build())
                                ext_cache = act.getExternalCacheDir()
                                tmp_dir = ext_cache.getAbsolutePath() if ext_cache is not None else self.user_data_dir
                                cam_path = os.path.join(tmp_dir, f'cam_tmp_{int(time.time() * 1000)}.jpg')
                                state['file_path'] = cam_path
                                state['uri'] = autoclass('android.net.Uri').fromFile(autoclass('java.io.File')(cam_path))

                            def _on_cam_res(req_code, res_code, intent_data):
                                if req_code != req_id:
                                    return
                                try:
                                    android_activity.unbind(on_activity_result=_on_cam_res)
                                except Exception:
                                    pass
                                if res_code != -1:
                                    if version_cls.SDK_INT >= 29 and state['uri'] is not None:
                                        try:
                                            act.getContentResolver().delete(state['uri'], None, None)
                                        except Exception:
                                            pass
                                    elif state['file_path'] and os.path.exists(state['file_path']):
                                        try:
                                            os.remove(state['file_path'])
                                        except Exception:
                                            pass
                                    return

                                def _cam_worker():
                                    try:
                                        if version_cls.SDK_INT >= 29 and state['uri'] is not None:
                                            raw = _read_uri_bytes(state['uri'])
                                            try:
                                                act.getContentResolver().delete(state['uri'], None, None)
                                            except Exception:
                                                pass
                                            _process_and_finish(raw_bytes=raw)
                                        else:
                                            fp = state['file_path']
                                            _process_and_finish(src_file=fp)
                                            if fp and os.path.exists(fp):
                                                try:
                                                    os.remove(fp)
                                                except Exception:
                                                    pass
                                    except Exception as ex:
                                        Clock.schedule_once(lambda dt, e=ex: self.notify(f'Erreur caméra : {e}', 'error'), 0)

                                threading.Thread(target=_cam_worker, daemon=True).start()

                            android_activity.bind(on_activity_result=_on_cam_res)
                            cam_intent = Intent(MediaStore.ACTION_IMAGE_CAPTURE)
                            cam_intent.putExtra(MediaStore.EXTRA_OUTPUT, cast('android.os.Parcelable', state['uri']))
                            cam_intent.addFlags(Intent.FLAG_GRANT_WRITE_URI_PERMISSION | Intent.FLAG_GRANT_READ_URI_PERMISSION)
                            act.startActivityForResult(cam_intent, req_id)
                        except Exception as ex:
                            self.notify(f'Erreur caméra : {ex}', 'error')

                    from android.permissions import Permission, check_permission, request_permissions
                    if check_permission(Permission.CAMERA):
                        _launch_camera()
                    else:
                        request_permissions(
                            [Permission.CAMERA],
                            lambda p, g: Clock.schedule_once(
                                lambda dt: _launch_camera() if (g and g[0]) else self.notify('Permission caméra refusée.', 'error'),
                                0.1,
                            ),
                        )
                    return

                req_id = 7401

                def _on_gal_res(req_code, res_code, intent_data):
                    if req_code != req_id:
                        return
                    try:
                        android_activity.unbind(on_activity_result=_on_gal_res)
                    except Exception:
                        pass
                    if res_code != -1 or intent_data is None:
                        return
                    uri = intent_data.getData()
                    if uri is None:
                        return

                    def _gal_worker():
                        try:
                            raw = _read_uri_bytes(uri)
                            _process_and_finish(raw_bytes=raw)
                        except Exception as ex:
                            Clock.schedule_once(lambda dt, e=ex: self.notify(f'Erreur lecture image : {e}', 'error'), 0)

                    threading.Thread(target=_gal_worker, daemon=True).start()

                android_activity.bind(on_activity_result=_on_gal_res)
                gal_intent = Intent(Intent.ACTION_GET_CONTENT)
                gal_intent.setType('image/*')
                gal_intent.addCategory(Intent.CATEGORY_OPENABLE)
                act.startActivityForResult(Intent.createChooser(gal_intent, StringCls('Choisir une image')), req_id)
            except Exception as exc:
                self.notify(f'Erreur sélection image : {exc}', 'error')
            return

        if platform == 'win':
            def _win_pick_worker():
                try:
                    import ctypes
                    from ctypes import wintypes

                    class OPENFILENAMEW(ctypes.Structure):
                        _fields_ = [
                            ('lStructSize', wintypes.DWORD),
                            ('hwndOwner', wintypes.HWND),
                            ('hInstance', wintypes.HINSTANCE),
                            ('lpstrFilter', wintypes.LPCWSTR),
                            ('lpstrCustomFilter', wintypes.LPWSTR),
                            ('nMaxCustFilter', wintypes.DWORD),
                            ('nFilterIndex', wintypes.DWORD),
                            ('lpstrFile', wintypes.LPWSTR),
                            ('nMaxFile', wintypes.DWORD),
                            ('lpstrFileTitle', wintypes.LPWSTR),
                            ('nMaxFileTitle', wintypes.DWORD),
                            ('lpstrInitialDir', wintypes.LPCWSTR),
                            ('lpstrTitle', wintypes.LPCWSTR),
                            ('Flags', wintypes.DWORD),
                            ('nFileOffset', wintypes.WORD),
                            ('nFileExtension', wintypes.WORD),
                            ('lpstrDefExt', wintypes.LPCWSTR),
                            ('lCustData', wintypes.LPARAM),
                            ('lpfnHook', ctypes.c_void_p),
                            ('lpTemplateName', wintypes.LPCWSTR),
                            ('pvReserved', ctypes.c_void_p),
                            ('dwReserved', wintypes.DWORD),
                            ('FlagsEx', wintypes.DWORD),
                        ]

                    buf = ctypes.create_unicode_buffer(1024)
                    ofn = OPENFILENAMEW()
                    ofn.lStructSize = ctypes.sizeof(OPENFILENAMEW)
                    ofn.hwndOwner = None
                    ofn.lpstrFilter = 'Images (*.png;*.jpg;*.jpeg;*.webp;*.bmp)\x00*.png;*.jpg;*.jpeg;*.webp;*.bmp\x00Tous (*.*)\x00*.*\x00\x00'
                    ofn.lpstrFile = ctypes.cast(buf, wintypes.LPWSTR)
                    ofn.nMaxFile = 1024
                    ofn.lpstrTitle = 'Choisir une image du plat'
                    ofn.Flags = 0x00001000 | 0x00000800 | 0x00000008
                    if ctypes.windll.comdlg32.GetOpenFileNameW(ctypes.byref(ofn)):
                        chosen = buf.value
                        if chosen:
                            _process_and_finish(src_file=chosen)
                except Exception as exc:
                    Clock.schedule_once(lambda dt, e=exc: self.notify(f'Erreur sélection image : {e}', 'error'), 0)

            threading.Thread(target=_win_pick_worker, daemon=True).start()
            return

        from kivy.uix.filechooser import FileChooserIconView
        fc_box = MDBoxLayout(orientation='vertical', spacing=dp(10), size_hint_y=None, height=min(dp(440), Window.height * 0.72))
        fc = FileChooserIconView(path=os.path.expanduser('~'), filters=['*.png', '*.jpg', '*.jpeg', '*.webp', '*.bmp'])
        fc_box.add_widget(fc)
        fc_dlg_ref = {'dlg': None}

        def _confirm_fc(*_):
            if fc.selection:
                chosen = fc.selection[0]
                if fc_dlg_ref['dlg']:
                    fc_dlg_ref['dlg'].dismiss()
                threading.Thread(target=lambda: _process_and_finish(src_file=chosen), daemon=True).start()

        fc_btns = MDBoxLayout(orientation='horizontal', spacing=dp(8), size_hint=(1, None), height=dp(44))
        fc_btns.add_widget(self._ui_card_btn('ANNULER', (0.92, 0.93, 0.95, 1), text_color=(0.35, 0.35, 0.4, 1), size_hint_x=0.45, height=44, on_release=lambda *a: fc_dlg_ref['dlg'].dismiss() if fc_dlg_ref['dlg'] else None))
        fc_btns.add_widget(self._ui_card_btn('CHOISIR', (0.09, 0.44, 0.84, 1), icon='check', size_hint_x=0.55, height=44, on_release=_confirm_fc))
        fc_box.add_widget(fc_btns)
        fc_dlg = MDDialog(title='Choisir une image', type='custom', content_cls=fc_box, size_hint=(0.94, None), radius=[18, 18, 18, 18], buttons=[])
        fc_dlg_ref['dlg'] = fc_dlg
        self._fit_dialog(fc_dlg)
        fc_dlg.open()

    def _upload_product_image_to_server(self, local_img_path: str, filename: str, on_done, product_id: str = ''):
        import shutil

        if not local_img_path or not os.path.exists(local_img_path):
            on_done(False, '', 'Fichier image local introuvable.')
            return

        url = f'{self.api_base}/api/upload_image'
        headers = {'User-Agent': 'MagProRestoMobile/Android'}
        if getattr(self, 'store', None) and self.store.exists('config'):
            pin = str(self.store.get('config').get('server_pin', '') or '').strip()
            if pin:
                headers['X-Server-PIN'] = pin

        primary_key, _ = self.image_cache.build_server_keys(
            self.local_server_ip,
            self.external_server_ip,
            self.active_server_ip,
        )

        def _worker():
            try:
                with open(local_img_path, 'rb') as img_fp:
                    resp = requests.post(
                        url,
                        files={'image': (filename, img_fp, 'image/jpeg')},
                        data={'filename': filename},
                        headers=headers,
                        timeout=(10, 35),
                        verify=False,
                    )
                res_json = {}
                try:
                    res_json = resp.json() if resp.content else {}
                except Exception:
                    res_json = {}

                if resp.status_code == 200 and isinstance(res_json, dict) and res_json.get('status') == 'success':
                    final_name = str(res_json.get('filename') or filename).strip()
                    if product_id and getattr(self, 'image_cache', None):
                        try:
                            safe_name = urllib.parse.quote(final_name)
                            cached_target = self.image_cache.get_cache_path(primary_key, str(product_id), safe_name)
                            if cached_target:
                                tmp_cache = f'{cached_target}.tmp'
                                shutil.copyfile(local_img_path, tmp_cache)
                                os.replace(tmp_cache, cached_target)
                                self.image_cache.clean_old_versions(primary_key, str(product_id), os.path.basename(cached_target))
                                self.image_cache.register_cached_path(primary_key, str(product_id), final_name, cached_target)
                        except Exception:
                            pass
                    Clock.schedule_once(lambda dt: on_done(True, final_name, ''), 0)
                    return

                raw_err = res_json.get('message', '') if isinstance(res_json, dict) else f'Erreur HTTP {resp.status_code}'
                err_msg = ServerProtocol.translate_server_error_fr(raw_err or f'Erreur serveur ({resp.status_code})')
                Clock.schedule_once(lambda dt, m=err_msg: on_done(False, '', m), 0)
            except requests.exceptions.Timeout:
                Clock.schedule_once(lambda dt: on_done(False, '', "Délai dépassé lors de l'envoi de l'image."), 0)
            except Exception as exc:
                Clock.schedule_once(lambda dt, e=exc: on_done(False, '', f'Erreur réseau : {e}'), 0)

        threading.Thread(target=_worker, daemon=True).start()

    def open_menu_browser(self, instance=None):
        try:
            webbrowser.open(f'{self.api_base}/menu/0')
            self.notify('Ouverture du menu...', 'info')
        except Exception as exc:
            self.notify(f'Erreur navigateur : {exc}', 'error')

    def download_report_mobile(self, report_type: str):
        now = time.time()
        if now - getattr(self, '_last_pdf_card_click_time', 0) < 0.45:
            return
        self._last_pdf_card_click_time = now

        if getattr(self, 'smart_pdf_dialog', None):
            try:
                self.smart_pdf_dialog.dismiss()
            except Exception:
                pass

        if not self.admin_start_date or not self.admin_end_date:
            self.admin_start_date = datetime.now().strftime('%Y-%m-%d')
            self.admin_end_date = self.admin_start_date

        report_names = {
            'net_caisse': 'TOTAL EN CAISSE',
            'ventes_payees': 'Ventes Payées',
            'dettes_ventes': 'Dettes Ventes',
        }
        names_map = {
            'net_caisse': 'Caisse_Totale',
            'ventes_payees': 'Ventes_Payees',
            'dettes_ventes': 'Dettes_Ventes',
        }
        rep_name = report_names.get(report_type, 'Rapport')
        clean_name = names_map.get(report_type, 'Rapport')
        fname = f"MagPro_Resto_{clean_name}_{self.admin_start_date}_au_{self.admin_end_date}.pdf"

        stats_snap = dict(getattr(self, '_latest_admin_stats', None) or {})
        if not stats_snap:
            stats_snap = {
                'total_caisse': self.lbl_caisse.text if getattr(self, 'lbl_caisse', None) else '0,00 DA',
                'ventes_payees': self.lbl_ventes_payees.text if getattr(self, 'lbl_ventes_payees', None) else '0,00 DA',
                'dettes_ventes': self.lbl_dettes_ventes.text if getattr(self, 'lbl_dettes_ventes', None) else '0,00 DA',
                'profit_total': self.lbl_total_profit.text if getattr(self, 'lbl_total_profit', None) else '0,00 DA',
                'depenses': self.lbl_total_depenses.text if getattr(self, 'lbl_total_depenses', None) else '0,00 DA',
                'customer_debts': self.lbl_total_creance.text if getattr(self, 'lbl_total_creance', None) else '0,00 DA',
                'supplier_debts': self.lbl_total_dette.text if getattr(self, 'lbl_total_dette', None) else '0,00 DA',
            }

        sig_payload = {
            'api_base': self.api_base,
            'type': report_type,
            'start_date': self.admin_start_date,
            'end_date': self.admin_end_date,
            'stats': stats_snap,
        }
        doc_sig = hashlib.sha256(
            json.dumps(sig_payload, sort_keys=True, default=str).encode('utf-8')
        ).hexdigest()

        state_key = f'report_pdf_state_{report_type}'
        cached = self.store.get(state_key) if self.store and self.store.exists(state_key) else {}

        is_downloaded_fresh = (
            isinstance(cached, dict)
            and cached.get('sig') == doc_sig
            and self._check_pdf_exists(cached.get('path', ''), cached.get('uri', ''))
        )

        state_box = {
            'ready': is_downloaded_fresh,
            'path': cached.get('path', '') if is_downloaded_fresh else '',
            'uri_str': cached.get('uri', '') if is_downloaded_fresh else '',
            'fname': cached.get('fname', fname) if is_downloaded_fresh else fname,
            'busy': False,
        }

        period_txt = (
            f'Le {self.admin_start_date}'
            if self.admin_start_date == self.admin_end_date
            else f'Du {self.admin_start_date} au {self.admin_end_date}'
        )

        content = MDBoxLayout(orientation='vertical', spacing=dp(12), size_hint_y=None, adaptive_height=True, padding=[0, dp(2), 0, dp(2)])
        badge = self._ui_icon_pill(
            'file-check-outline' if is_downloaded_fresh else 'file-pdf-box',
            (0.90, 0.98, 0.92, 1) if is_downloaded_fresh else (1, 0.93, 0.93, 1),
            (0.04, 0.62, 0.25, 1) if is_downloaded_fresh else (0.82, 0.16, 0.16, 1),
            size_dp=56,
            radius=28,
            icon_size='28sp',
        )
        badge.pos_hint = {'center_x': 0.5}
        content.add_widget(badge)
        content.add_widget(MDLabel(text=f'Rapport : {rep_name}', halign='center', font_style='H6', bold=True, theme_text_color='Primary', size_hint_y=None, height=dp(28)))

        info_card = MDCard(orientation='vertical', padding=[dp(12), dp(10)], spacing=dp(6), radius=[12], elevation=0, md_bg_color=(0.95, 0.97, 1, 1), line_color=(0.84, 0.88, 0.95, 1), line_width=1, size_hint_y=None, adaptive_height=True)
        lbl_status = self._ui_wrap_label(
            f"Déjà téléchargé ({period_txt}) :\n{self.fix_text(state_box['fname'])}"
            if is_downloaded_fresh
            else f"Rapport prêt ({period_txt}) à télécharger ou partager.",
            font_style='Caption',
            halign='center',
            bold=True,
            theme_color='Secondary',
            min_h=18,
        )
        info_card.add_widget(lbl_status)
        content.add_widget(info_card)

        btn_primary = self._ui_card_btn(
            'OUVRIR' if is_downloaded_fresh else 'TÉLÉCHARGER',
            (0.09, 0.44, 0.84, 1) if is_downloaded_fresh else (0.04, 0.62, 0.25, 1),
            icon='file-eye-outline' if is_downloaded_fresh else 'download',
            size_hint_x=0.54,
            height=48,
            font_size='12.5sp',
            elevation=1,
        )
        btn_share = self._ui_card_btn(
            'PARTAGER',
            (0.0, 0.55, 0.62, 1),
            icon='share-variant',
            size_hint_x=0.46,
            height=48,
            font_size='12.5sp',
            elevation=1,
        )

        def _parse_uri(uri_str: str):
            if uri_str and platform == 'android':
                try:
                    from jnius import autoclass
                    return autoclass('android.net.Uri').parse(uri_str)
                except Exception:
                    return None
            return None

        def _mark_downloaded(f_nm: str, saved_path: str, saved_uri):
            uri_str = str(saved_uri.toString()) if saved_uri is not None else ''
            if self.store:
                self.store.put(state_key, sig=doc_sig, path=saved_path, uri=uri_str, fname=f_nm)
            state_box['ready'] = True
            state_box['path'] = saved_path
            state_box['uri_str'] = uri_str
            state_box['fname'] = f_nm

            btn_primary.md_bg_color = (0.09, 0.44, 0.84, 1)
            btn_primary._lbl.text = 'OUVRIR'
            btn_primary._ico.icon = 'file-eye-outline'
            if hasattr(badge, '_bg_color_instr') and badge._bg_color_instr:
                badge._bg_color_instr.rgba = (0.90, 0.98, 0.92, 1)
            badge._ico.icon = 'file-check-outline'
            badge._ico.text_color = (0.04, 0.62, 0.25, 1)
            lbl_status.text = f'Enregistré dans Téléchargements :\n{self.fix_text(f_nm)}'

        def _download_from_server(then_action: str | None = None):
            if not self.is_server_reachable:
                self.notify('Non connecté au serveur', 'error')
                return
            if state_box['busy'] or getattr(self, '_is_downloading_pdf', False):
                self.notify('Téléchargement déjà en cours...', 'warning')
                return
            state_box['busy'] = True
            self._is_downloading_pdf = True
            btn_primary.disabled = True
            btn_share.disabled = True
            self.notify('Génération du document...', 'info')

            url = (
                f'{self.api_base}/api/download_summary_report'
                f'?type={report_type}&start_date={self.admin_start_date}&end_date={self.admin_end_date}'
            )
            headers = ApiClient.build_headers()

            def _worker():
                err_msg = ''
                err_level = 'error'
                saved_path = ''
                saved_uri = None
                try:
                    with requests.get(
                        url,
                        headers=headers,
                        stream=True,
                        timeout=(10, 45),
                        verify=False,
                    ) as response:
                        if response.status_code == 200:
                            if 'application/json' in response.headers.get('Content-Type', ''):
                                err_msg = response.json().get('message', 'Aucune transaction trouvée.')
                                err_level = 'warning'
                            else:
                                buf = bytearray()
                                for chunk in response.iter_content(chunk_size=8192):
                                    if chunk:
                                        buf.extend(chunk)
                                raw_bytes = bytes(buf)
                                if not raw_bytes.startswith(b'%PDF'):
                                    err_msg = "Le fichier reçu n'est pas valide."
                                else:
                                    saved_path, saved_uri = self._save_bytes_to_downloads(fname, raw_bytes, 'application/pdf')
                        elif response.status_code == 404:
                            err_msg = 'Aucune donnée disponible pour cette période.'
                            err_level = 'warning'
                        else:
                            err_msg = f'Erreur serveur ({response.status_code})'
                except Exception as exc:
                    err_msg = f'Erreur : {exc}'
                finally:
                    self._is_downloading_pdf = False

                def _finish_ui(dt):
                    state_box['busy'] = False
                    btn_primary.disabled = False
                    btn_share.disabled = False
                    if err_msg:
                        self.notify(err_msg, err_level)
                        return
                    _mark_downloaded(fname, saved_path, saved_uri)
                    self.notify(f'Document enregistré : {fname}', 'success')
                    if then_action == 'share':
                        self._share_or_open_exported_file(saved_path, saved_uri, 'application/pdf', action='share')
                    elif then_action == 'view':
                        self._share_or_open_exported_file(saved_path, saved_uri, 'application/pdf', action='view')

                Clock.schedule_once(_finish_ui, 0)

            threading.Thread(target=_worker, daemon=True).start()

        def _on_primary_tap(*args):
            if state_box['busy']:
                return
            if state_box['ready'] and self._check_pdf_exists(state_box['path'], state_box['uri_str']):
                self._share_or_open_exported_file(state_box['path'], _parse_uri(state_box['uri_str']), 'application/pdf', action='view')
            else:
                _download_from_server(then_action=None)

        def _on_share_tap(*args):
            if state_box['busy']:
                return
            if state_box['ready'] and self._check_pdf_exists(state_box['path'], state_box['uri_str']):
                self._share_or_open_exported_file(state_box['path'], _parse_uri(state_box['uri_str']), 'application/pdf', action='share')
            else:
                _download_from_server(then_action='share')

        btn_primary.bind(on_release=_on_primary_tap)
        btn_share.bind(on_release=_on_share_tap)

        actions_row = MDBoxLayout(orientation='horizontal', spacing=dp(8), size_hint=(1, None), height=dp(48))
        actions_row.add_widget(btn_primary)
        actions_row.add_widget(btn_share)
        content.add_widget(actions_row)
        content.add_widget(
            self._ui_card_btn(
                'FERMER',
                (0.92, 0.93, 0.95, 1),
                text_color=(0.35, 0.35, 0.4, 1),
                height=44,
                on_release=lambda x: self.smart_pdf_dialog.dismiss() if getattr(self, 'smart_pdf_dialog', None) else None,
            )
        )

        self.smart_pdf_dialog = MDDialog(
            title='',
            type='custom',
            content_cls=content,
            radius=[20, 20, 20, 20],
            size_hint=(0.94, None),
            buttons=[],
        )
        self._fit_dialog(self.smart_pdf_dialog, top_pad=16, side_pad=14, bottom_pad=14, spacer_top=0)
        self.smart_pdf_dialog.open()

    def _build_tables_screen(self):
        screen = MDScreen(name='tables')
        screen.md_bg_color = (0.95, 0.96, 0.98, 1)
        layout = MDBoxLayout(orientation='vertical')

        self.tables_toolbar = MDCard(
            orientation='horizontal',
            size_hint=(1, None),
            height=dp(64),
            radius=[0, 0, 20, 20],
            elevation=3,
            md_bg_color=(0.09, 0.44, 0.84, 1),
            padding=[dp(12), dp(8)],
            spacing=dp(10),
        )
        self.btn_tables_left = self._ui_icon_pill(
            'arrow-left',
            (1, 1, 1, 0.18),
            (1, 1, 1, 1),
            on_release=lambda x: self._on_tables_left_tap(),
            size_dp=40,
            radius=20,
            icon_size='21sp',
            border_color=(1, 1, 1, 0.25),
        )
        self.tables_toolbar.add_widget(self.btn_tables_left)
        self.lbl_tables_title = MDLabel(
            text='Tables & Salle',
            bold=True,
            font_size='18sp',
            theme_text_color='Custom',
            text_color=(1, 1, 1, 1),
            halign='left',
            valign='middle',
            size_hint_x=1,
        )
        self.tables_toolbar.add_widget(self.lbl_tables_title)

        self.btn_tables_tv = self._ui_icon_pill(
            'clipboard-list-outline',
            (1, 1, 1, 0.16),
            (1, 1, 1, 1),
            on_release=lambda x: self.open_quick_sales_dialog(),
            size_dp=38,
            radius=19,
            icon_size='20sp',
        )
        self.btn_tables_tv.opacity = 0
        self.btn_tables_tv.disabled = True
        self.btn_tables_tv.size = (0, 0)
        self.tables_toolbar.add_widget(self.btn_tables_tv)

        self.btn_tables_pending = self._ui_icon_pill(
            'cloud-sync-outline',
            (1, 1, 1, 0.16),
            (1, 1, 1, 1),
            on_release=lambda x: self.open_pending_orders_dialog(),
            size_dp=38,
            radius=19,
            icon_size='20sp',
        )
        self.tables_toolbar.add_widget(self.btn_tables_pending)

        self.btn_tables_logout = self._ui_icon_pill(
            'logout',
            (0.86, 0.16, 0.18, 1),
            (1, 1, 1, 1),
            on_release=lambda x: self.confirm_logout(),
            size_dp=38,
            radius=19,
            icon_size='20sp',
            border_color=(1, 1, 1, 0.30),
        )
        self.tables_toolbar.add_widget(self.btn_tables_logout)
        layout.add_widget(self.tables_toolbar)

        vr_box = MDBoxLayout(size_hint_y=None, height=dp(72), padding=[dp(12), dp(10), dp(12), dp(6)])
        vr_box.add_widget(
            self._ui_card_btn(
                'VENTE RAPIDE (À EMPORTER)',
                (0.92, 0.44, 0.08, 1),
                icon='lightning-bolt',
                height=52,
                radius=14,
                font_size='15.5sp',
                elevation=2,
                on_release=self.open_quick_sale,
            )
        )
        layout.add_widget(vr_box)

        self.rv_tables = TableRecycleView()
        layout.add_widget(self.rv_tables)
        screen.add_widget(layout)
        return screen

    def update_tables_header(self):
        if not hasattr(self, 'tables_toolbar'):
            return
        if self.move_mode:
            self.tables_toolbar.md_bg_color = (0.88, 0.45, 0.08, 1)
            self.lbl_tables_title.text = 'Mode Transfert...'
            self.btn_tables_left._ico.icon = 'close'
            self.btn_tables_left.size = (dp(40), dp(40))
            self.btn_tables_left.opacity = 1
            self.btn_tables_left.disabled = False
        else:
            self.tables_toolbar.md_bg_color = (0.09, 0.44, 0.84, 1)
            self.lbl_tables_title.text = 'Tables & Salle'
            self.btn_tables_left.size = (0, 0)
            self.btn_tables_left.opacity = 0
            self.btn_tables_left.disabled = True

    def _on_tables_left_tap(self):
        if self.move_mode:
            self.cancel_move(True)

    def start_refresh(self):
        self.stop_refresh()
        self._refresh_tables_event = Clock.schedule_interval(self.silent_refresh, TABLES_REFRESH_INTERVAL)

    def stop_refresh(self):
        if self._refresh_tables_event:
            self._refresh_tables_event.cancel()
            self._refresh_tables_event = None

    def silent_refresh(self, dt):
        if self.sm.current == 'tables' and not self.request_pending:
            self.fetch_tables(manual=False)

    def fetch_tracking_config(self):
        def on_success(req, res):
            self._tracking_config_fetched = True
            res_dict = res if isinstance(res, dict) else {}
            new_tracking = bool(res_dict.get('order_tracking_enabled', False))
            new_tv = bool(res_dict.get('tv_display_enabled', new_tracking)) if 'tv_display_enabled' in res_dict else new_tracking
            changed = (self.order_tracking_enabled != new_tracking) or (self.tv_display_enabled != new_tv)
            self.order_tracking_enabled = new_tracking
            self.tv_display_enabled = new_tv
            if hasattr(self, 'btn_tables_tv') and self.btn_tables_tv:
                if new_tracking:
                    self.btn_tables_tv.size = (dp(38), dp(38))
                    self.btn_tables_tv.opacity = 1
                    self.btn_tables_tv.disabled = False
                else:
                    self.btn_tables_tv.size = (0, 0)
                    self.btn_tables_tv.opacity = 0
                    self.btn_tables_tv.disabled = True
            if changed:
                self._last_tables_sig = None
                if self.cache_store.exists('tables'):
                    self.update_tables(None, self.cache_store.get('tables')['data'])

        UrlRequest(f'{self.api_base}/api/tracking_config', on_success=on_success, timeout=4)

    def fetch_tables(self, manual: bool = False):
        if self.request_pending:
            return
        self.request_pending = True
        if not self._tracking_config_fetched or manual:
            self.fetch_tracking_config()
        if self.cache_store.exists('tables'):
            self.update_tables(None, self.cache_store.get('tables')['data'])

        def on_success(req, result):
            self.is_offline_mode = False
            self.request_pending = False
            if isinstance(result, list):
                self.update_tables(req, result)
                self.cache_store.put('tables', data=result)
            self.process_offline_queue()

        def on_error(req, error):
            self.request_pending = False
            self.is_offline_mode = True
            if manual:
                self.notify('Impossible de charger les tables (hors ligne)', 'warning')

        UrlRequest(f'{self.api_base}/api/tables', on_success=on_success, on_failure=on_error, on_error=on_error, timeout=10)

    def update_tables(self, req, result):
        self.request_pending = False
        if not result or not isinstance(result, list) or not getattr(self, 'rv_tables', None):
            return
        try:
            local_updates = {}
            for key in self.offline_store.keys():
                if key.startswith('offline_') and not key.startswith('offline_vr_'):
                    try:
                        parts = key.split('_')
                        if len(parts) >= 3:
                            t_id = int(parts[1])
                            s_id = int(parts[2])
                            data = self.offline_store.get(key)['order_data']
                            local_total = sum(float(i['price']) * float(i['qty']) for i in data.get('items', []))
                            if t_id not in local_updates:
                                local_updates[t_id] = {'seats': {}}
                            local_updates[t_id]['seats'][s_id] = local_total
                    except Exception:
                        pass

            sorted_tables = sorted(result, key=lambda x: str(x.get('name', '')))
            rv_items = []
            sig_list = []

            for raw_t in sorted_tables:
                t = dict(raw_t)
                tid_int = int(t.get('id') or 0)
                occupied_seats = list(t.get('occupied_seats') or [])
                try:
                    table_total = float(t.get('total', 0) or 0)
                except Exception:
                    table_total = 0.0
                status = t.get('status', 'available')

                if tid_int in local_updates:
                    t['status'] = 'occupied'
                    offline_seats_map = local_updates[tid_int]['seats']
                    seats_cache_key = f'seats_{tid_int}'
                    if self.cache_store.exists(seats_cache_key):
                        cached_seats = dict(self.cache_store.get(seats_cache_key)['data'] or {})
                        for s_num, s_tot in offline_seats_map.items():
                            cached_seats[str(s_num)] = {'amount': s_tot, 'trans_id': None}
                        table_total = sum(float(v.get('amount', 0) or 0) for v in cached_seats.values())
                    elif status == 'occupied' and len(occupied_seats) <= 1 and any(s in occupied_seats for s in offline_seats_map):
                        table_total = sum(offline_seats_map.values())
                    else:
                        table_total += sum(offline_seats_map.values())
                    status = 'occupied'
                    occupied_seats = list(set(occupied_seats) | set(offline_seats_map.keys()))
                    t['occupied_seats'] = occupied_seats
                    t['total'] = table_total

                if status == 'occupied' and table_total <= 0 and tid_int not in local_updates:
                    status = 'available'
                    t['status'] = 'available'

                is_calling = t.get('is_calling', 0) == 1 or t.get('is_calling_waiter', 0) == 1
                is_split_chairs = (
                    status == 'occupied'
                    and 0 not in occupied_seats
                    and len(occupied_seats) > 0
                    and not is_calling
                )

                if is_calling:
                    bg_color, txt_color, icon_name, info_text = [1, 0.84, 0, 1], [0.1, 0.1, 0.1, 1], 'bell-ring', 'Appel Serveur'
                elif is_split_chairs:
                    bg_color, txt_color, icon_name, info_text = [0.96, 0.97, 0.99, 1], [0.1, 0.12, 0.16, 1], 'table-furniture', ''
                elif status == 'occupied':
                    bg_color, txt_color, icon_name, info_text = [0.84, 0.24, 0.24, 1], [1, 1, 1, 1], 'silverware-fork-knife', FinancialEngine.format_money(table_total)
                elif status == 'reserved':
                    bg_color, txt_color, icon_name, info_text = [0.92, 0.52, 0.05, 1], [1, 1, 1, 1], 'clock-outline', 'Réservé'
                else:
                    bg_color, txt_color, icon_name, info_text = [0.16, 0.62, 0.34, 1], [1, 1, 1, 1], 'table-furniture', 'Libre'

                show_megaphone = bool(self.tv_display_enabled and status == 'occupied')
                try:
                    chairs_count = int(t.get('chairs') or 4)
                except Exception:
                    chairs_count = 4

                sig_list.append((tid_int, t.get('name', ''), status, round(table_total, 2), is_calling, tuple(sorted(occupied_seats)), chairs_count, show_megaphone))
                rv_items.append({
                    'table_id': tid_int,
                    'text_name': self.fix_text(t.get('name', '')),
                    'text_info': info_text,
                    'icon_name': icon_name,
                    'card_bg_color': bg_color,
                    'text_color': txt_color,
                    'show_megaphone': show_megaphone,
                    'is_split_chairs': is_split_chairs,
                    'chairs_count': chairs_count,
                    'occupied_seats': occupied_seats,
                    'raw_table': t,
                })

            new_sig = tuple(sig_list)
            if new_sig != self._last_tables_sig:
                self._last_tables_sig = new_sig
                self.rv_tables.data = rv_items
                self.rv_tables.refresh_from_data()
        except Exception as exc:
            logging.error(f'Update tables error: {exc}')

    def handle_table_card_tap(self, table_data: dict):
        is_calling = table_data.get('is_calling', 0) == 1 or table_data.get('is_calling_waiter', 0) == 1
        if is_calling:
            UrlRequest(
                f'{self.api_base}/api/call_waiter',
                req_body=json.dumps({'table_id': table_data['id'], 'action': 'reset'}),
                method='POST',
                on_success=lambda r, res: [self.notify('Appel serveur acquitté', 'success'), self.fetch_tables(manual=False)],
                on_failure=lambda r, e: self.notify("Erreur lors de l'acquittement", 'error'),
                timeout=6,
            )
            return

        if self.move_mode:
            self.process_destination_selection(table_data)
            return

        self.current_table = table_data
        occupied_seats = table_data.get('occupied_seats', []) or []
        if table_data.get('status') == 'occupied' and 0 in occupied_seats:
            self.open_seat_order(0)
        else:
            self.show_chairs_dialog(table_data)

    def mark_table_ready(self, table_id, table_name):
        UrlRequest(
            f'{self.api_base}/api/set_order_ready',
            req_body=json.dumps({'table_id': table_id}),
            method='POST',
            on_success=lambda r, res: (
                self.notify(f'Appel lancé pour la table : {table_name}', 'success')
                if isinstance(res, dict) and res.get('status') == 'success'
                else self.notify("Erreur lors de l'appel", 'error')
            ),
            on_failure=lambda r, e: self.notify('Erreur serveur', 'error'),
            timeout=5,
        )

    def mark_quick_sale_ready(self, trans_id, desc):
        def on_success(req, res):
            if isinstance(res, dict) and res.get('status') == 'success':
                ticket_num = res.get('ticket_num', desc)
                self.notify(f'Appel lancé pour le ticket #{ticket_num}', 'success')
                if getattr(self, 'dialog_qs', None):
                    self.dialog_qs.dismiss()
            else:
                self.notify("Erreur lors de l'appel", 'error')

        UrlRequest(
            f'{self.api_base}/api/set_order_ready',
            req_body=json.dumps({'transaction_id': trans_id}),
            method='POST',
            on_success=on_success,
            on_failure=lambda r, e: self.notify('Erreur serveur', 'error'),
            timeout=5,
        )

    def open_quick_sales_dialog(self):
        self.notify('Recherche des commandes...', 'info')
        UrlRequest(
            f'{self.api_base}/api/quick_sales_pending',
            on_success=self._show_quick_sales_dialog,
            on_failure=lambda r, e: self.notify('Erreur serveur', 'error'),
            on_error=lambda r, e: self.notify('Erreur serveur', 'error'),
            timeout=5,
        )

    def _show_quick_sales_dialog(self, req, results):
        content = MDBoxLayout(orientation='vertical', spacing=dp(10), size_hint_y=None, height=min(dp(450), Window.height * 0.72), padding=[0, dp(2), 0, 0])
        scroll = MDScrollView(size_hint_y=1, bar_width=dp(3))
        list_layout = MDBoxLayout(orientation='vertical', adaptive_height=True, spacing=dp(8), padding=[dp(2), dp(2), dp(2), dp(4)])
        if not results:
            list_layout.add_widget(MDLabel(text='Aucune vente en préparation.', halign='center', theme_text_color='Hint', font_style='Subtitle2', size_hint_y=None, height=dp(80)))
        else:
            for r in results:
                card = MDCard(
                    orientation='horizontal',
                    size_hint_y=None,
                    height=dp(68),
                    padding=[dp(12), dp(8)],
                    spacing=dp(10),
                    radius=[12],
                    elevation=0,
                    md_bg_color=(0.97, 0.98, 0.99, 1),
                    line_color=(0.88, 0.90, 0.94, 1),
                    line_width=1,
                )
                info_box = MDBoxLayout(orientation='vertical', size_hint_x=1, pos_hint={'center_y': 0.5}, spacing=dp(2))
                ticket_display = r.get('ticket_num', r.get('description', ''))
                info_box.add_widget(MDLabel(text=f'Commande N° {ticket_display}', font_style='Subtitle2', bold=True, theme_text_color='Primary'))
                info_box.add_widget(MDLabel(text=f"{r.get('time', '')}  •  {FinancialEngine.format_money(r.get('amount', 0))}", theme_text_color='Secondary', font_style='Caption'))
                card.add_widget(info_box)
                btn_call = self._ui_card_btn('PRÊT', (0.04, 0.62, 0.25, 1), icon='bell-ring', height=38, radius=10, size_hint_x=None, font_size='12.5sp', on_release=lambda x, tid=r['id'], desc=r['description']: self.mark_quick_sale_ready(tid, desc))
                btn_call.width = dp(96)
                btn_call.pos_hint = {'center_y': 0.5}
                card.add_widget(btn_call)
                list_layout.add_widget(card)
        scroll.add_widget(list_layout)
        content.add_widget(scroll)
        content.add_widget(self._ui_card_btn('FERMER', (0.92, 0.93, 0.95, 1), text_color=(0.35, 0.35, 0.4, 1), height=44, on_release=lambda x: self.dialog_qs.dismiss()))

        self.dialog_qs = MDDialog(title='Ventes Rapides (TV)', type='custom', content_cls=content, size_hint=(0.94, None), radius=[18, 18, 18, 18], buttons=[])
        self._fit_dialog(self.dialog_qs)
        self.dialog_qs.open()

    def _merge_offline_seats(self, table_id: int, server_seats: dict) -> dict:
        merged = dict(server_seats or {})
        prefix = f'offline_{table_id}_'
        for key in self.offline_store.keys():
            if key.startswith(prefix):
                try:
                    seat_str = key.replace(prefix, '')
                    data = self.offline_store.get(key)['order_data']
                    tot = sum(float(i['price']) * float(i['qty']) for i in data.get('items', []))
                    merged[seat_str] = {'amount': tot, 'trans_id': None}
                except Exception:
                    pass
        return merged

    def show_chairs_dialog(self, table: dict):
        self.stop_refresh()
        self.current_table = table
        try:
            chair_count = int(table.get('chairs', 0) or 0)
        except Exception:
            chair_count = 0
        if chair_count == 0:
            self.open_seat_order(0)
            return

        def on_success(req, res):
            seats_dict = res if isinstance(res, dict) else {}
            self.cache_store.put(f"seats_{table['id']}", data=seats_dict)
            merged = self._merge_offline_seats(table['id'], seats_dict)
            if '0' in merged:
                self.open_seat_order(0)
            else:
                self._build_chairs_dialog(table, merged)

        UrlRequest(
            f"{self.api_base}/api/table_seats/{table['id']}",
            on_success=on_success,
            on_failure=lambda r, e: self._load_seats_offline(table),
            on_error=lambda r, e: self._load_seats_offline(table),
            timeout=8,
        )

    def _load_seats_offline(self, table: dict):
        try:
            chair_count = int(table.get('chairs', 0) or 0)
        except Exception:
            chair_count = 0
        if chair_count == 0:
            self.open_seat_order(0)
            return
        key = f"seats_{table['id']}"
        cached = self.cache_store.get(key)['data'] if self.cache_store.exists(key) else {}
        merged = self._merge_offline_seats(table['id'], cached)
        if '0' in merged:
            self.open_seat_order(0)
        else:
            self._build_chairs_dialog(table, merged)

    def _build_chairs_dialog(self, table: dict, seats_status: dict):
        if getattr(self, 'dialog_chairs', None):
            self.dialog_chairs.dismiss()
        self.current_table = table
        try:
            chair_count = int(table.get('chairs', 4) or 4)
        except Exception:
            chair_count = 4

        content = MDBoxLayout(orientation='vertical', size_hint_y=None, adaptive_height=True, spacing=dp(10), padding=[0, dp(4), 0, 0])
        has_individual = any(str(i) in seats_status for i in range(1, chair_count + 1))

        if not has_individual:
            group_status = seats_status.get('0')
            group_bg = (0.86, 0.24, 0.24, 1) if group_status else (0.09, 0.44, 0.84, 1)
            amount = float(group_status['amount']) if group_status else 0.0
            card_group = MDCard(size_hint_y=None, height=dp(66), radius=[12], md_bg_color=group_bg, elevation=1, ripple_behavior=True, on_release=lambda x: self.open_seat_order(0))
            box_g = MDBoxLayout(orientation='horizontal', padding=[dp(14), dp(8)], spacing=dp(10))
            box_g.add_widget(MDIcon(icon='account-group', theme_text_color='Custom', text_color=(1, 1, 1, 1), font_size='30sp', pos_hint={'center_y': 0.5}))
            box_g.add_widget(MDLabel(text=f'TABLE ENTIÈRE (GROUPE)\n{FinancialEngine.format_money(amount)}' if amount > 0 else 'TABLE ENTIÈRE (GROUPE)', halign='center', bold=True, theme_text_color='Custom', text_color=(1, 1, 1, 1)))
            if group_status:
                box_g.add_widget(MDIconButton(icon='swap-horizontal', theme_text_color='Custom', text_color=(1, 1, 1, 1), on_release=lambda x: self.initiate_move_direct(table, 0)))
            card_group.add_widget(box_g)
            content.add_widget(card_group)
            content.add_widget(MDSeparator(height=dp(1), color=(0.88, 0.90, 0.94, 1)))

        grid_chairs = MDGridLayout(cols=2, spacing=dp(8), adaptive_height=True)
        for i in range(1, chair_count + 1):
            s_stat = seats_status.get(str(i))
            is_busy = s_stat is not None
            amt = float(s_stat['amount']) if is_busy else 0.0
            card = MDCard(
                size_hint_y=None,
                height=dp(84),
                radius=[12],
                md_bg_color=(0.86, 0.24, 0.24, 1) if is_busy else (0.16, 0.62, 0.34, 1),
                elevation=0,
                ripple_behavior=True,
                on_release=lambda x, s=i: self.open_seat_order(s),
            )
            card_box = MDBoxLayout(orientation='vertical', padding=[dp(8), dp(6)], spacing=dp(2))
            row_header = MDBoxLayout(size_hint_y=None, height=dp(28))
            row_header.add_widget(MDIcon(icon='seat', theme_text_color='Custom', text_color=(1, 1, 1, 1), font_size='20sp'))
            if is_busy:
                row_header.add_widget(MDIconButton(icon='swap-horizontal', icon_size='18sp', theme_text_color='Custom', text_color=(1, 1, 1, 1), on_release=lambda x, s=i: self.initiate_move_direct(table, s)))
            card_box.add_widget(row_header)
            card_box.add_widget(MDLabel(text=f'Chaise {i}', halign='center', bold=True, theme_text_color='Custom', text_color=(1, 1, 1, 1), font_style='Subtitle2'))
            card_box.add_widget(MDLabel(text=FinancialEngine.format_money(amt) if is_busy else 'Libre', halign='center', theme_text_color='Custom', text_color=(1, 1, 1, 0.92), font_style='Caption', bold=True))
            card.add_widget(card_box)
            grid_chairs.add_widget(card)

        content.add_widget(grid_chairs)
        content.add_widget(
            self._ui_card_btn(
                'FERMER',
                (0.92, 0.93, 0.95, 1),
                text_color=(0.35, 0.35, 0.4, 1),
                height=44,
                on_release=lambda x: self.dialog_chairs.dismiss() if getattr(self, 'dialog_chairs', None) else None,
            )
        )

        def _on_chairs_dismiss(inst):
            if getattr(self, 'dialog_chairs', None) is inst:
                self.dialog_chairs = None
            Clock.schedule_once(
                lambda dt: self.start_refresh()
                if self.sm and self.sm.current == 'tables' and not getattr(self, 'dialog_chairs', None)
                else None,
                0,
            )

        self.dialog_chairs = MDDialog(
            title=f"Table : {self.fix_text(table['name'])}",
            type='custom',
            content_cls=content,
            size_hint=(0.94, None),
            radius=[18, 18, 18, 18],
            buttons=[],
        )
        self.dialog_chairs.bind(on_dismiss=_on_chairs_dismiss)
        self._fit_dialog(self.dialog_chairs)
        self.dialog_chairs.open()

    def initiate_move_direct(self, table_info: dict, seat_num: int):
        if getattr(self, 'dialog_chairs', None):
            self.dialog_chairs.dismiss()
        self._start_move_mode(table_info, seat_num)

    def initiate_move(self, table_info: dict):
        if self.move_mode:
            return
        if table_info.get('status') != 'occupied' and not (table_info.get('occupied_seats') or []):
            self.notify('Table vide, rien à transférer', 'warning')
            return
        UrlRequest(
            f"{self.api_base}/api/table_seats/{table_info['id']}",
            on_success=lambda r, res: self._show_move_options_dialog(table_info, res or {}),
            on_failure=lambda r, e: self.notify('Échec de connexion au serveur', 'error'),
            on_error=lambda r, e: self.notify('Échec de connexion au serveur', 'error'),
            timeout=8,
        )

    def _show_move_options_dialog(self, table_info: dict, occupied_dict: dict):
        if not occupied_dict:
            self.notify('Table vide, rien à transférer', 'warning')
            return
        keys = list(occupied_dict.keys())
        if keys == ['0']:
            self._start_move_mode(table_info, 0)
            return

        content = MDBoxLayout(orientation='vertical', size_hint_y=None, adaptive_height=True, spacing=dp(10), padding=[0, dp(4), 0, 0])
        if '0' in occupied_dict:
            content.add_widget(
                self._ui_card_btn(
                    f"Transférer toute la table ({self.fix_text(table_info['name'])})",
                    (0.88, 0.45, 0.08, 1),
                    icon='swap-horizontal',
                    height=46,
                    on_release=lambda x: self._start_move_and_close(table_info, 0),
                )
            )
        else:
            content.add_widget(MDLabel(text="Choisir l'élément à déplacer :", halign='center', bold=True, size_hint_y=None, height=dp(24)))
            for seat_num, data in sorted(occupied_dict.items(), key=lambda kv: int(kv[0])):
                content.add_widget(
                    self._ui_card_btn(
                        f"Chaise {seat_num} ({FinancialEngine.format_money(data.get('amount', 0))})",
                        (0.09, 0.44, 0.84, 1),
                        icon='seat',
                        height=44,
                        on_release=lambda x, s=int(seat_num): self._start_move_and_close(table_info, s),
                    )
                )
        content.add_widget(self._ui_card_btn('ANNULER', (0.92, 0.93, 0.95, 1), text_color=(0.35, 0.35, 0.4, 1), height=44, on_release=lambda x: self.dialog_move_select.dismiss()))

        self.dialog_move_select = MDDialog(title='Options de transfert', type='custom', content_cls=content, size_hint=(0.90, None), radius=[18, 18, 18, 18], buttons=[])
        self._fit_dialog(self.dialog_move_select)
        self.dialog_move_select.open()

    def _start_move_and_close(self, table_info: dict, seat_num: int):
        if getattr(self, 'dialog_move_select', None):
            self.dialog_move_select.dismiss()
        self._start_move_mode(table_info, seat_num)

    def _start_move_mode(self, table_info: dict, seat_num: int):
        self.move_mode = True
        self.move_source_data = {'table': table_info, 'seat': int(seat_num)}
        what = 'la table' if int(seat_num) == 0 else f'la chaise {seat_num}'
        self.notify(f"Déplacement de {what} ({table_info['name']})... Sélectionnez la destination", 'info')
        self.update_tables_header()

    def process_destination_selection(self, dest_table: dict, preferred_seat=None):
        if not self.move_mode or not self.move_source_data:
            return
        source = self.move_source_data['table']
        source_seat = int(self.move_source_data['seat'])
        is_same_table = str(source['id']) == str(dest_table['id'])

        if is_same_table and source_seat == 0:
            self.notify('Destination identique !', 'error')
            self.cancel_move(show_notification=False)
            return

        dest_occ = [int(s) for s in (dest_table.get('occupied_seats') or [])]
        dest_occ_set = set(dest_occ)
        raw_chairs = int(dest_table.get('chairs') or 0)
        has_sub_seats = any(s > 0 for s in dest_occ)

        if raw_chairs > 0:
            dest_chairs_count = raw_chairs
        elif has_sub_seats:
            max_s = max([s for s in dest_occ if s > 0] or [0])
            dest_chairs_count = max(4, max_s)
        elif dest_table.get('status') != 'available' and 0 not in dest_occ_set:
            dest_chairs_count = 4
        else:
            dest_chairs_count = 0

        if dest_table.get('status') == 'occupied' and (0 in dest_occ_set or dest_chairs_count == 0):
            self.notify('Action refusée : Table déjà occupée', 'error')
            self.cancel_move(show_notification=False)
            return

        if preferred_seat is not None:
            pref = int(preferred_seat)
            if is_same_table and pref == source_seat:
                self.notify('Destination identique !', 'error')
                self.cancel_move(show_notification=False)
                return
            if pref not in dest_occ_set:
                self.show_move_confirmation(source, source_seat, dest_table, pref)
                return
            self.notify(f'La chaise {pref} est déjà occupée, choisissez une chaise libre', 'warning')

        if dest_chairs_count == 0 and len(dest_occ_set) == 0:
            self.show_move_confirmation(source, source_seat, dest_table, 0)
            return

        free_seats = [i for i in range(1, dest_chairs_count + 1) if i not in dest_occ_set]
        if not free_seats:
            self.notify('Action refusée : Aucune chaise libre sur cette table', 'error')
            self.cancel_move(show_notification=False)
            return

        allow_group = dest_table.get('status') != 'occupied' and len(dest_occ_set) == 0 and not is_same_table
        self._show_dest_chairs_dialog(source, source_seat, dest_table, free_seats, allow_group=allow_group)

    def _show_dest_chairs_dialog(self, source: dict, source_seat: int, dest_table: dict, free_seats: list, allow_group: bool = False):
        if getattr(self, 'dialog_empty_options', None):
            self.dialog_empty_options.dismiss()

        content = MDBoxLayout(orientation='vertical', size_hint_y=None, adaptive_height=True, spacing=dp(10), padding=[0, dp(4), 0, 0])
        if allow_group:
            content.add_widget(
                self._ui_card_btn(
                    'TABLE ENTIÈRE (GROUPE)',
                    (0.09, 0.44, 0.84, 1),
                    icon='account-group',
                    height=46,
                    on_release=lambda x: self._confirm_move_choice(source, source_seat, dest_table, 0),
                )
            )
            content.add_widget(MDLabel(text='Ou choisir une chaise :', halign='center', font_style='Caption', theme_text_color='Secondary', adaptive_height=True))

        cols = 3 if len(free_seats) > 4 else 2
        rows = (len(free_seats) + cols - 1) // cols
        scroll_h = min(dp(260), max(dp(56), rows * dp(54)))
        scroll = MDScrollView(size_hint_y=None, height=scroll_h)
        grid = MDGridLayout(cols=cols, spacing=dp(8), adaptive_height=True, padding=[dp(2), dp(2), dp(2), dp(4)])
        for s in free_seats:
            grid.add_widget(
                self._ui_card_btn(
                    f'Chaise {s}',
                    (0.16, 0.62, 0.34, 1),
                    height=44,
                    on_release=lambda x, target_s=s: self._confirm_move_choice(source, source_seat, dest_table, target_s),
                )
            )
        scroll.add_widget(grid)
        content.add_widget(scroll)
        content.add_widget(self._ui_card_btn('ANNULER', (0.92, 0.93, 0.95, 1), text_color=(0.35, 0.35, 0.4, 1), height=44, on_release=lambda x: [self.dialog_empty_options.dismiss(), self.cancel_move(True)]))

        self.dialog_empty_options = MDDialog(
            title=f"Destination : {self.fix_text(dest_table['name'])}",
            type='custom',
            content_cls=content,
            size_hint=(0.92, None),
            radius=[18, 18, 18, 18],
            buttons=[],
        )
        self._fit_dialog(self.dialog_empty_options)
        self.dialog_empty_options.open()

    def _confirm_move_choice(self, source: dict, source_seat: int, dest_table: dict, target_seat: int):
        if getattr(self, 'dialog_empty_options', None):
            self.dialog_empty_options.dismiss()
        self.show_move_confirmation(source, source_seat, dest_table, target_seat)

    def show_move_confirmation(self, source: dict, source_seat: int, dest: dict, target_seat: int = 1):
        what = 'toute la table' if int(source_seat) == 0 else f'la chaise {source_seat}'
        target_desc = 'Table entière' if int(target_seat) == 0 else f'Chaise {target_seat}'
        self.dialog_move_confirm = self._ui_confirm_dialog(
            title='Confirmer le transfert',
            message=f"Transférer {what} de '{self.fix_text(source['name'])}' vers '{self.fix_text(dest['name'])}' ?\n\nDestination : {target_desc}",
            confirm_text='OUI, TRANSFÉRER',
            cancel_text='NON',
            icon='swap-horizontal',
            confirm_icon='check-circle-outline',
            accent_color=(0.88, 0.45, 0.08, 1),
            soft_bg=(1, 0.96, 0.90, 1),
            border_color=(0.94, 0.80, 0.62, 1),
            on_confirm=lambda: self.execute_move(source, source_seat, dest, target_seat),
        )

    def execute_move(self, source: dict, source_seat: int, dest: dict, target_seat: int = 1):
        src_seat = int(source_seat)
        dst_seat = int(target_seat)
        if src_seat == 0 and dst_seat == 0:
            path = '/api/move_table'
            payload = {'source_id': source['id'], 'dest_id': dest['id']}
        else:
            path = '/api/move_seat'
            payload = {
                'table_id': source['id'],
                'source_seat': src_seat,
                'dest_table_id': dest['id'],
                'dest_seat': dst_seat,
            }
        self._last_move_pair = (source['id'], dest['id'])
        self.notify('Transfert en cours...', 'info')
        UrlRequest(
            f'{self.api_base}{path}',
            req_body=json.dumps(payload),
            method='POST',
            on_success=lambda r, res: self.on_move_success(res),
            on_failure=lambda r, e: [self.notify('Erreur serveur', 'error'), self.cancel_move(False)],
            on_error=lambda r, e: [self.notify('Erreur serveur', 'error'), self.cancel_move(False)],
            timeout=10,
        )

    def on_move_success(self, res):
        if isinstance(res, dict) and res.get('status') == 'success':
            self.notify('Transfert effectué avec succès', 'success')
            for tid in getattr(self, '_last_move_pair', ()):
                s_key = f'seats_{tid}'
                if self.cache_store and self.cache_store.exists(s_key):
                    try:
                        self.cache_store.delete(s_key)
                    except Exception:
                        pass
            self._last_tables_sig = None
        else:
            msg = res.get('message', 'Échec du transfert') if isinstance(res, dict) else 'Échec du transfert'
            self.notify(msg, 'error')
        self.cancel_move(show_notification=False)

    def cancel_move(self, show_notification: bool = True):
        self.move_mode = False
        self.move_source_data = None
        if show_notification:
            self.notify('Transfert annulé', 'info')
        self.update_tables_header()
        self.fetch_tables(manual=True)

    def _build_order_screen(self):
        screen = MDScreen(name='order')
        screen.md_bg_color = (0.95, 0.96, 0.98, 1)
        root_layout = MDBoxLayout(orientation='vertical')
        header_container = MDBoxLayout(orientation='vertical', adaptive_height=True, md_bg_color=(1, 1, 1, 1))

        self.order_toolbar = self._create_modern_header(
            'Commande',
            on_back=lambda x: self.go_back(),
            mode_icon='silverware-fork-knife',
            on_right=lambda x: self.open_cart_screen(),
        )
        header_container.add_widget(self.order_toolbar)

        search_row = MDBoxLayout(
            orientation='horizontal',
            padding=[dp(12), dp(10), dp(12), dp(6)],
            spacing=dp(8),
            size_hint_y=None,
            height=dp(66),
            md_bg_color=(1, 1, 1, 1),
        )
        search_card = MDCard(
            orientation='horizontal',
            size_hint_x=1,
            size_hint_y=None,
            height=dp(52),
            radius=[12],
            elevation=0,
            md_bg_color=(0.95, 0.96, 0.98, 1),
            line_color=(0.86, 0.88, 0.93, 1),
            line_width=1,
            padding=[dp(12), dp(2), dp(8), dp(2)],
            spacing=dp(8),
            pos_hint={'center_y': 0.5},
        )
        search_card.add_widget(MDIcon(icon='magnify', theme_text_color='Secondary', font_size='20sp', size_hint_x=None, width=dp(22), pos_hint={'center_y': 0.5}))
        self.search_field = SmartTextField(
            hint_text='Rechercher un plat...',
            mode='line',
            active_line=False,
            line_color_normal=(0, 0, 0, 0),
            line_color_focus=(0, 0, 0, 0),
            pos_hint={'center_y': 0.5},
        )
        self.search_field.bind(text=self.filter_products_live)
        search_card.add_widget(self.search_field)
        self._bind_card_focus(search_card, self.search_field)
        search_row.add_widget(search_card)
        header_container.add_widget(search_row)

        filter_box = MDBoxLayout(orientation='vertical', size_hint_y=None, height=dp(52), padding=[dp(12), 0, dp(12), dp(8)])
        family_card = MDCard(
            size_hint=(1, 1),
            radius=[12],
            md_bg_color=(0.95, 0.96, 0.98, 1),
            line_color=(0.86, 0.88, 0.93, 1),
            line_width=1,
            elevation=0,
            ripple_behavior=True,
            on_release=self.open_category_selection,
        )
        card_content = MDBoxLayout(orientation='horizontal', padding=[dp(12), 0, dp(10), 0], spacing=dp(8))
        card_content.add_widget(MDIcon(icon='shape-outline', theme_text_color='Primary', font_size='19sp', size_hint_x=None, width=dp(22), pos_hint={'center_y': 0.5}))
        self.btn_category_select = MDLabel(
            text=FAM_ALL,
            theme_text_color='Custom',
            text_color=(0.15, 0.17, 0.22, 1),
            font_style='Subtitle2',
            bold=True,
            halign='left',
            valign='center',
            font_name='ArabicFont',
        )
        card_content.add_widget(self.btn_category_select)
        card_content.add_widget(MDIcon(icon='chevron-down', pos_hint={'center_y': 0.5}, theme_text_color='Secondary', size_hint_x=None, width=dp(22)))
        family_card.add_widget(card_content)
        filter_box.add_widget(family_card)
        header_container.add_widget(filter_box)
        header_container.add_widget(MDSeparator(height=dp(1), color=(0.89, 0.91, 0.94, 1)))
        root_layout.add_widget(header_container)

        self.rv_products = ProductGridRV()
        self.rv_products.size_hint_y = 1
        root_layout.add_widget(self.rv_products)

        self.order_bottom_bar = MDBoxLayout(
            orientation='horizontal',
            size_hint_y=None,
            height=dp(64),
            padding=[dp(10), dp(6), dp(10), dp(6)],
            spacing=dp(8),
            md_bg_color=(1, 1, 1, 1),
        )
        self.btn_reminder = self._ui_card_btn(
            'RAPPEL',
            (0.92, 0.45, 0.08, 1),
            icon='bell-ring',
            height=50,
            radius=14,
            size_hint_x=0.36,
            font_size='14sp',
            elevation=1,
            on_release=self.send_reminder,
        )
        self.cart_bar = MDCard(
            size_hint_x=1.0,
            size_hint_y=None,
            height=dp(50),
            padding=[dp(14), dp(6)],
            md_bg_color=(0.09, 0.44, 0.84, 1),
            radius=[14],
            ripple_behavior=True,
            on_release=lambda x: self.open_cart_screen(),
            elevation=2,
        )
        cart_box = MDBoxLayout(orientation='horizontal', spacing=dp(8))
        cart_box.add_widget(MDIcon(icon='cart-outline', theme_text_color='Custom', text_color=(1, 1, 1, 1), font_size='22sp', size_hint_x=None, width=dp(24), pos_hint={'center_y': 0.5}))
        self.lbl_cart_count = MDLabel(text='PANIER (0)', theme_text_color='Custom', text_color=(1, 1, 1, 1), bold=True, halign='left', valign='middle', size_hint_x=0.48, font_style='Subtitle2')
        self.lbl_cart_total = MDLabel(text='0,00 DA', theme_text_color='Custom', text_color=(1, 1, 1, 1), bold=True, halign='right', valign='middle', font_style='Subtitle1', size_hint_x=0.52)
        cart_box.add_widget(self.lbl_cart_count)
        cart_box.add_widget(self.lbl_cart_total)
        cart_box.add_widget(MDIcon(icon='chevron-right', theme_text_color='Custom', text_color=(1, 1, 1, 0.9), font_size='22sp', size_hint_x=None, width=dp(20), pos_hint={'center_y': 0.5}))
        self.cart_bar.add_widget(cart_box)
        self.order_bottom_bar.add_widget(self.cart_bar)
        root_layout.add_widget(self.order_bottom_bar)
        screen.add_widget(root_layout)
        return screen

    def open_quick_sale(self, instance=None):
        self.stop_refresh()
        self.stop_admin_auto_refresh()
        self.current_table = None
        self.current_seat = 0
        self.has_saved_server_order = False
        self.current_editing_server_id = None
        self.current_editing_date = None
        self.cart = []
        self.update_cart_btn()
        if self.rv_products:
            self.rv_products.scroll_y = 1.0
        self.toggle_reminder_button(show=False)
        self.order_toolbar.title = 'Vente Rapide (BV)'
        self.order_toolbar.subtitle = 'À emporter / Comptoir'
        self.order_toolbar.md_bg_color = (0.90, 0.44, 0.08, 1)
        self.order_toolbar.mode_icon = 'lightning-bolt'
        self.cart_bar.md_bg_color = (0.90, 0.44, 0.08, 1)
        self.sm.transition.direction = 'left'
        self.sm.current = 'order'
        self.search_field.clear()
        self.current_selected_category = 'Tout'
        self.btn_category_select.text = FAM_ALL
        self.load_products()

    def open_seat_order(self, seat_num: int):
        if self.current_table is None:
            self.notify('Veuillez sélectionner une table', 'error')
            if getattr(self, 'dialog_chairs', None):
                self.dialog_chairs.dismiss()
            return
        if getattr(self, 'dialog_chairs', None):
            self.dialog_chairs.dismiss()

        self.current_seat = int(seat_num)
        self.current_editing_server_id = None
        self.current_editing_date = None
        self.stop_refresh()
        self.cart = []
        self.update_cart_btn()
        if self.rv_products:
            self.rv_products.scroll_y = 1.0

        occ_list_str = [str(x) for x in (self.current_table.get('occupied_seats') or [])]
        is_seat_occupied = str(self.current_seat) in occ_list_str
        self.has_saved_server_order = is_seat_occupied
        self.toggle_reminder_button(show=is_seat_occupied)

        table_name = self.current_table['name']
        self.order_toolbar.title = self.fix_text(f'Table {table_name}')
        self.order_toolbar.subtitle = 'Table entière (Groupe)' if self.current_seat == 0 else f'Chaise {self.current_seat}'
        self.order_toolbar.md_bg_color = (0.04, 0.56, 0.45, 1)
        self.order_toolbar.mode_icon = 'silverware-fork-knife'
        self.cart_bar.md_bg_color = (0.04, 0.56, 0.45, 1)

        self.sm.transition.direction = 'left'
        self.sm.current = 'order'
        self.search_field.clear()
        self.current_selected_category = 'Tout'
        self.btn_category_select.text = FAM_ALL
        self.load_products()

        expected_table_id = int(self.current_table['id'])
        expected_seat = int(self.current_seat)
        offline_key = f'offline_{expected_table_id}_{expected_seat}'
        cached_cart_key = f'cart_{expected_table_id}_{expected_seat}'

        if self.offline_store.exists(offline_key):
            local_data = self.offline_store.get(offline_key)['order_data']
            self.on_cart_loaded(None, local_data.get('items', []), expected_table_id, expected_seat)
            self.notify('Chargement de la commande hors ligne', 'info')
        elif not self.is_offline_mode and self.is_server_reachable:
            url = f'{self.api_base}/api/cart_details'
            payload = {'table_id': expected_table_id, 'seat_number': expected_seat}
            headers = ApiClient.build_headers()

            def _worker():
                try:
                    resp = requests.post(url, json=payload, headers=headers, timeout=10, verify=False)
                    if resp.status_code == 200:
                        data = resp.json()
                        Clock.schedule_once(lambda dt: self.on_cart_loaded(resp, data, expected_table_id, expected_seat), 0)
                except Exception:
                    if is_seat_occupied and self.cache_store.exists(cached_cart_key):
                        cached_items = self.cache_store.get(cached_cart_key).get('items', [])
                        Clock.schedule_once(lambda dt: self.on_cart_loaded(None, cached_items, expected_table_id, expected_seat), 0)

            threading.Thread(target=_worker, daemon=True).start()
        elif is_seat_occupied and self.cache_store.exists(cached_cart_key):
            cached_items = self.cache_store.get(cached_cart_key).get('items', [])
            self.on_cart_loaded(None, cached_items, expected_table_id, expected_seat)
            self.notify('Chargement depuis le cache hors ligne', 'info')

    def on_cart_loaded(self, req, result, expected_table_id=None, expected_seat=None):
        if req is not None:
            if self.sm.current != 'order':
                return
            if expected_table_id is not None:
                if (
                    not self.current_table
                    or int(self.current_table.get('id', -1)) != int(expected_table_id)
                    or (expected_seat is not None and int(self.current_seat) != int(expected_seat))
                ):
                    return

        local_new_items = [i for i in self.cart if i.get('unique_id')]
        loaded_cart = []
        prod_map = {str(p.get('id')): p for p in self.all_products}
        if isinstance(result, list):
            for item in result:
                if not isinstance(item, dict):
                    continue
                it = dict(item)
                if 'quantity' in it:
                    it['qty'] = float(it.get('quantity') or 1)
                elif 'qty' not in it:
                    it['qty'] = 1.0
                else:
                    it['qty'] = float(it.get('qty') or 1)
                prod_ref = prod_map.get(str(it.get('id')))
                if prod_ref:
                    if not it.get('category'):
                        it['category'] = str(prod_ref.get('category', '') or '')
                    if not it.get('special_prices') and ' + ' not in str(it.get('name', '')):
                        it['special_prices'] = prod_ref.get('special_prices') or []
                        it.setdefault('original_unit_price', float(prod_ref.get('price', it.get('price', 0)) or 0))
                it.setdefault('original_unit_price', float(it.get('price', 0) or 0))
                it.setdefault('addons_total', 0.0)
                if not it.get('category'):
                    it['category'] = ''
                loaded_cart.append(it)

        self.cart = loaded_cart + local_new_items
        self.update_cart_btn()
        if req is not None:
            if expected_table_id is not None and expected_seat is not None:
                try:
                    self.cache_store.put(f'cart_{int(expected_table_id)}_{int(expected_seat)}', items=loaded_cart)
                except Exception:
                    pass
            self.has_saved_server_order = len(loaded_cart) > 0
            self.toggle_reminder_button(show=self.has_saved_server_order)

    def load_products(self):
        if self.cache_store.exists('products'):
            cached_prods = self.cache_store.get('products')['data']
            self._apply_products_list(cached_prods)

        self._products_fetch_token = getattr(self, '_products_fetch_token', 0) + 1
        token = self._products_fetch_token
        self._fetch_products_page(offset=0, accumulated=[], token=token)
        self.fetch_categories()

    def _fetch_products_page(self, offset: int, accumulated: list, token: int):
        if token != getattr(self, '_products_fetch_token', 0):
            return

        def on_success(req, result):
            if token != getattr(self, '_products_fetch_token', 0):
                return
            if isinstance(result, dict):
                page_items = result.get('data', [])
                total = int(result.get('total', len(page_items)))
            elif isinstance(result, list):
                page_items = result
                total = len(page_items)
            else:
                page_items = []
                total = 0

            combined = accumulated + page_items
            if offset == 0 and not self.all_products:
                self._apply_products_list(combined)

            if len(page_items) >= PRODUCTS_PAGE_SIZE and len(combined) < total:
                self._fetch_products_page(offset + PRODUCTS_PAGE_SIZE, combined, token)
            else:
                self._apply_products_list(combined)
                self.cache_store.put('products', data=combined)

        def on_error(req, error):
            self.is_offline_mode = True

        UrlRequest(
            f'{self.api_base}/api/products?offset={offset}&limit={PRODUCTS_PAGE_SIZE}',
            on_success=on_success,
            on_failure=on_error,
            on_error=on_error,
            timeout=10,
        )

    def fetch_categories(self):
        if self.cache_store.exists('categories_list'):
            cached_cats = self.cache_store.get('categories_list')['data']
            self.available_categories = ['Tout'] + sorted([str(c) for c in cached_cats if c], key=str.lower)

        def on_success(req, result):
            if isinstance(result, list):
                self.available_categories = ['Tout'] + sorted([str(c) for c in result if c], key=str.lower)
                self.cache_store.put('categories_list', data=result)

        if self.is_server_reachable:
            UrlRequest(f'{self.api_base}/api/categories', on_success=on_success, timeout=10)

    def open_category_selection(self, instance):
        if not self.available_categories:
            self.available_categories = ['Tout']
            self.fetch_categories()
        selectable = [c for c in self.available_categories if c not in ('Tout', FAM_ALL)]
        full_list = [FAM_ALL] + selectable
        cur_cat = FAM_ALL if self.current_selected_category == 'Tout' else self.current_selected_category
        options = [
            {
                'label': self.fix_text(fam),
                'code': fam,
                'icon': 'shape-outline' if fam == FAM_ALL else 'tag-outline',
                'color': (0.45, 0.48, 0.55, 1),
            }
            for fam in full_list
        ]
        self.dialog_categories = self._ui_filter_menu('Filtrer par famille', options, cur_cat, self._confirm_cat_selection)

    def _confirm_cat_selection(self, category: str):
        self.current_selected_category = 'Tout' if category == FAM_ALL else category
        self.search_field.clear()
        self.btn_category_select.text = FAM_ALL if category == FAM_ALL else self.fix_text(category)
        self._reapply_current_product_filters()

    def filter_products_live(self, instance, text):
        if self._search_timer:
            self._search_timer.cancel()
        self._search_timer = Clock.schedule_once(lambda dt: self._reapply_current_product_filters(), 0.22)

    def _apply_products_list(self, raw_list: list):
        if not isinstance(raw_list, list):
            raw_list = []
        cleaned = [p for p in raw_list if isinstance(p, dict) and not ServerProtocol.is_default_product(p)]
        cleaned.sort(key=lambda x: str(x.get('name', '')).lower())
        query = self.search_field.get_value().lower().strip() if getattr(self, 'search_field', None) else ''
        current_filter_sig = (self.current_selected_category, query)
        filter_changed = current_filter_sig != getattr(self, '_last_rv_filter_sig', None)
        if cleaned == self.all_products and getattr(self, 'rv_products', None) and self.rv_products.data and not filter_changed:
            return
        had_data = bool(getattr(self, 'rv_products', None) and self.rv_products.data)
        self.all_products = cleaned
        self._reapply_current_product_filters(reset_scroll=(not had_data or filter_changed))
        if self.sm and self.sm.current == 'manage_products':
            self._reapply_manage_product_filters(reset_scroll=False)

    def _reapply_current_product_filters(self, reset_scroll: bool = True):
        self._order_filter_seq = getattr(self, '_order_filter_seq', 0) + 1
        seq = self._order_filter_seq
        cat = self.current_selected_category
        query = self.search_field.get_value().lower().strip() if getattr(self, 'search_field', None) else ''
        products_snapshot = list(self.all_products)

        def _filter_worker():
            base = products_snapshot if cat in ('Tout', FAM_ALL) else [p for p in products_snapshot if str(p.get('category', '')) == cat]
            if query:
                tokens = query.split()
                base = [p for p in base if all(tok in str(p.get('name', '')).lower() for tok in tokens)]
            Clock.schedule_once(lambda dt: self.prepare_products_for_rv(base, reset_scroll=reset_scroll, filter_seq=seq), 0)

        threading.Thread(target=_filter_worker, daemon=True).start()

    def prepare_products_for_rv(self, products_list: list, reset_scroll: bool = True, filter_seq: int = None):
        if filter_seq is not None and filter_seq != getattr(self, '_order_filter_seq', 0):
            return
        if not getattr(self, 'rv_products', None):
            return
        query = self.search_field.get_value().lower().strip() if getattr(self, 'search_field', None) else ''
        self._last_rv_filter_sig = (self.current_selected_category, query)

        self.order_products_source = list(products_list)
        if not reset_scroll and self.rv_products.data:
            keep_count = min(len(self.order_products_source), max(50, getattr(self, 'order_page_offset', 50)))
            self.order_page_offset = 0
            self.is_loading_more_order = True
            batch = self.order_products_source[:keep_count]
            seq = getattr(self, '_order_filter_seq', 0)
            threading.Thread(
                target=self._process_order_batch_worker,
                args=(batch, False, len(batch), seq, True),
                daemon=True,
            ).start()
            return

        self.order_page_offset = 0
        self.is_loading_more_order = False
        self.rv_products.loading_lock = False
        self.rv_products.scroll_y = 1.0
        self.rv_products.data = []
        self.load_more_order_products(reset=True)

    def load_more_order_products(self, reset: bool = False):
        if getattr(self, 'is_loading_more_order', False) and not reset:
            return
        if reset:
            self.order_page_offset = 0
            self.is_loading_more_order = False
            if self.rv_products:
                self.rv_products.loading_lock = False
                self.rv_products.scroll_y = 1.0
                self.rv_products.data = []

        src = getattr(self, 'order_products_source', [])
        total_items = len(src)
        if self.order_page_offset >= total_items:
            self.is_loading_more_order = False
            if self.rv_products:
                self.rv_products.loading_lock = False
            return
        self.is_loading_more_order = True
        start = self.order_page_offset
        end = min(start + 50, total_items)
        batch = src[start:end]
        seq = getattr(self, '_order_filter_seq', 0)
        threading.Thread(
            target=self._process_order_batch_worker,
            args=(batch, reset, len(batch), seq, False),
            daemon=True,
        ).start()

    def _process_order_batch_worker(self, batch: list, reset: bool, batch_len: int, seq: int, replace_in_place: bool):
        today_str = datetime.now().strftime('%Y-%m-%d')
        _, candidate_keys = self.image_cache.build_server_keys(
            self.local_server_ip,
            self.external_server_ip,
            self.active_server_ip,
        )
        rv_data = []
        missing_images = []
        for p in batch:
            p_id = str(p.get('id', ''))
            image_filename = str(p.get('image') or '').strip()
            cached_url = ''
            if image_filename:
                cached_url = self.image_cache.resolve_cached_path(candidate_keys, p_id, image_filename)
                if not cached_url and self.is_server_reachable:
                    missing_images.append((p_id, image_filename))

            unit_val = str(p.get('unit', ''))
            is_exhausted = unit_val in (f'OFF_{today_str}', 'OFF_PERMANENT')
            price_val = float(p.get('price', 0) or 0)
            orig_val = float(p.get('original_price', price_val) or price_val)
            has_promo = bool(p.get('has_promo') and orig_val > price_val)

            rv_data.append({
                'name_display': self.fix_text(p.get('name', '')),
                'price_display': FinancialEngine.format_money(price_val),
                'image_url': cached_url,
                'image_filename': image_filename,
                'product_id': p_id,
                'raw_data': p,
                'is_exhausted': is_exhausted,
                'has_promo': has_promo,
                'selectable': True,
            })

        self._append_order_batch(rv_data, missing_images, reset, batch_len, seq, replace_in_place)

    def _replace_rv_data_preserve_scroll(self, rv, new_data: list):
        if not rv:
            return
        rv._scroll_gen = getattr(rv, '_scroll_gen', 0) + 1
        gen = rv._scroll_gen

        lm = getattr(rv, 'layout_manager', None)
        prev_h_cb = getattr(rv, '_pending_h_cb', None)
        if prev_h_cb and lm:
            try:
                lm.unbind(height=prev_h_cb)
            except Exception:
                pass
            rv._pending_h_cb = None

        prev_sy = max(0.0, min(1.0, float(getattr(rv, 'scroll_y', 1.0))))
        rv._restoring_scroll = True
        rv.loading_lock = True
        rv.data = new_data
        rv.refresh_from_data()

        def _apply_scroll(*_):
            if getattr(rv, '_scroll_gen', 0) != gen:
                return
            vp_h = max(1.0, float(rv.height))
            cur_lm = getattr(rv, 'layout_manager', None)
            content_h = 0.0
            if cur_lm is not None:
                content_h = max(
                    float(getattr(cur_lm, 'height', 0) or 0),
                    float(getattr(cur_lm, 'minimum_height', 0) or 0),
                )
            eff = getattr(rv, 'effect_y', None)
            if content_h <= vp_h:
                target_sy = 1.0
                if eff is not None:
                    eff.velocity = 0.0
                    if hasattr(eff, 'overscroll'):
                        eff.overscroll = 0.0
                    eff.min = 0.0
                    eff.max = 0.0
                    eff.value = 0.0
            else:
                scrollable_h = max(1.0, content_h - vp_h)
                target_sy = prev_sy
                if eff is not None:
                    eff.velocity = 0.0
                    if hasattr(eff, 'overscroll'):
                        eff.overscroll = 0.0
                    eff.min = -scrollable_h
                    eff.max = 0.0
                    eff.value = -target_sy * scrollable_h
            rv.scroll_y = target_sy
            if hasattr(rv, 'refresh_from_viewport'):
                rv.refresh_from_viewport()

        def _release_lock(*_):
            if getattr(rv, '_scroll_gen', 0) != gen:
                return
            _apply_scroll()
            rv._restoring_scroll = False
            rv.loading_lock = False

        Clock.schedule_once(_apply_scroll, 0)
        Clock.schedule_once(_release_lock, 0.05)

    @mainthread
    def _append_order_batch(self, new_data: list, missing_images: list, reset: bool, consumed_len: int, seq: int, replace_in_place: bool):
        if seq != getattr(self, '_order_filter_seq', 0) or not getattr(self, 'rv_products', None):
            self.is_loading_more_order = False
            return
        if replace_in_place:
            self.order_page_offset = consumed_len
            self._replace_rv_data_preserve_scroll(self.rv_products, new_data)
        else:
            self.order_page_offset = consumed_len if reset else (self.order_page_offset + consumed_len)
            self._preserve_rv_scroll_on_append(self.rv_products, new_data, reset=reset)
        self.is_loading_more_order = False

        if missing_images and self.is_server_reachable:
            Clock.schedule_once(
                lambda dt, items=missing_images: [
                    self.ensure_product_image(pid, fn) for pid, fn in items if self.is_server_reachable
                ],
                0.15,
            )

    def ensure_product_image(self, product_id: str, image_filename: str) -> str:
        fname = str(image_filename or '').strip()
        if not fname:
            return ''
        primary_key, candidate_keys = self.image_cache.build_server_keys(
            self.local_server_ip,
            self.external_server_ip,
            self.active_server_ip,
        )
        cached_path = self.image_cache.resolve_cached_path(candidate_keys, product_id, fname)
        if cached_path:
            return cached_path

        download_key = (primary_key, str(product_id), fname)
        if self.is_server_reachable and download_key not in self.active_downloads:
            safe_name = urllib.parse.quote(fname)
            urls = []
            for base in (
                self.api_base,
                ApiClient.build_base_url(self.local_server_ip),
                ApiClient.build_base_url(self.external_server_ip),
            ):
                if base:
                    u = f'{base}/api/images/{safe_name}'
                    if u not in urls:
                        urls.append(u)
            if urls:
                self.active_downloads.add(download_key)
                self.image_executor.submit(self._cache_image_worker, primary_key, urls, product_id, fname, download_key)
        return ''

    def _cache_image_worker(self, srv_key: str, urls, product_id: str, image_filename: str = '', download_key=None):
        temp_path = ''
        url_list = [urls] if isinstance(urls, str) else list(urls or [])
        track_key = download_key if download_key is not None else (url_list[0] if url_list else '')
        try:
            if not url_list:
                return
            final_path = self.image_cache.get_cache_path(srv_key, product_id, url_list[0])
            if not final_path:
                return
            if os.path.exists(final_path):
                if os.path.getsize(final_path) > 0:
                    self.image_cache.register_cached_path(srv_key, product_id, image_filename, final_path)
                    self._on_product_image_cached(product_id, final_path)
                    return
                try:
                    os.remove(final_path)
                except Exception:
                    pass

            temp_path = f'{final_path}.tmp'
            headers = ApiClient.build_headers(extra={'Accept': 'image/webp,image/apng,image/*,*/*;q=0.8'})
            session = self.image_cache.get_http_session()

            for _ in range(2):
                for url in url_list:
                    try:
                        resp = session.get(url, headers=headers, timeout=(4, 15), verify=False)
                        if resp.status_code == 200:
                            ctype = str(resp.headers.get('Content-Type', '')).lower()
                            if 'text/html' in ctype or 'application/json' in ctype:
                                continue
                            raw_bytes = resp.content
                            if not raw_bytes or len(raw_bytes) < 64:
                                continue
                            with open(temp_path, 'wb') as f:
                                f.write(raw_bytes)
                            if os.path.exists(final_path):
                                os.remove(final_path)
                            os.rename(temp_path, final_path)
                            self.image_cache.clean_old_versions(srv_key, product_id, os.path.basename(final_path))
                            self.image_cache.register_cached_path(srv_key, product_id, image_filename, final_path)
                            self._on_product_image_cached(product_id, final_path)
                            return
                    except Exception:
                        continue
                time.sleep(0.4)
        except Exception:
            pass
        finally:
            if temp_path and os.path.exists(temp_path):
                try:
                    os.remove(temp_path)
                except Exception:
                    pass
            if track_key:
                self.active_downloads.discard(track_key)

    @mainthread
    def _on_product_image_cached(self, product_id: str, image_path: str):
        for rv in (getattr(self, 'rv_products', None), getattr(self, 'rv_manage_products', None)):
            if not rv or not rv.data:
                continue
            for item in rv.data:
                if str(item.get('product_id')) == str(product_id):
                    item['image_url'] = image_path
                    break
            lm = getattr(rv, 'layout_manager', None)
            if lm:
                for child in lm.children:
                    if str(getattr(child, 'product_id', '')) == str(product_id):
                        if child.image_source != image_path:
                            child.image_source = image_path

    def toggle_reminder_button(self, show: bool = False):
        if not hasattr(self, 'order_bottom_bar'):
            return
        if self.btn_reminder.parent:
            self.order_bottom_bar.remove_widget(self.btn_reminder)
        if self.cart_bar.parent:
            self.order_bottom_bar.remove_widget(self.cart_bar)
        if show:
            self.cart_bar.size_hint_x = 0.64
            self.btn_reminder.size_hint_x = 0.36
            self.order_bottom_bar.add_widget(self.cart_bar)
            self.order_bottom_bar.add_widget(self.btn_reminder)
        else:
            self.cart_bar.size_hint_x = 1.0
            self.order_bottom_bar.add_widget(self.cart_bar)

    def send_reminder(self, instance):
        if self.is_offline_mode or not self.is_server_reachable:
            self.notify("Impossible d'envoyer un rappel en mode hors ligne", 'error')
            return
        if not self.current_table:
            self.notify('Rappel non disponible pour la vente rapide', 'warning')
            return
        now = time.time()
        if getattr(self, '_is_sending_reminder', False) or (now - getattr(self, '_last_reminder_click_time', 0) < 2.0):
            return
        self._last_reminder_click_time = now
        self._is_sending_reminder = True
        self.notify('Envoi du rappel en cours...', 'info')
        url = f'{self.api_base}/api/remind_order'
        payload = {
            'table_id': int(self.current_table['id']),
            'seat_number': int(self.current_seat),
            'user_name': (self.current_user_name or 'Mobile').strip(),
        }
        headers = ApiClient.build_headers()

        def _worker():
            try:
                resp = requests.post(url, json=payload, headers=headers, timeout=10, verify=False)
                res = resp.json() if resp.headers.get('Content-Type', '').startswith('application/json') else {}

                def _done(dt):
                    self._is_sending_reminder = False
                    if resp.status_code == 200 and isinstance(res, dict) and res.get('status') == 'success':
                        self.notify('Rappel envoyé en cuisine avec succès', 'success')
                    else:
                        msg = res.get('message') if isinstance(res, dict) and res.get('message') else "Échec de l'envoi du rappel"
                        self.notify(str(msg), 'error')

                Clock.schedule_once(_done, 0)
            except Exception:
                Clock.schedule_once(lambda dt: [setattr(self, '_is_sending_reminder', False), self.notify('Erreur de connexion au serveur', 'error')], 0)

        threading.Thread(target=_worker, daemon=True).start()

    def open_add_note_dialog(self, product: dict):
        if getattr(self, 'dialog_note', None):
            try:
                self.dialog_note.dismiss()
            except Exception:
                pass

        unit_price = FinancialEngine.to_decimal(product.get('price', 0))
        specials = product.get('special_prices') or []

        content = MDBoxLayout(orientation='vertical', spacing=dp(10), size_hint_y=None, adaptive_height=True, padding=[0, dp(2), 0, dp(2)])

        hdr_lbl = self._ui_wrap_label(self.fix_text(product.get('name', '')), font_style='H6', halign='center', bold=True, theme_color='Primary', min_h=24)
        hdr_lbl.max_lines = 2
        content.add_widget(hdr_lbl)

        price_lbl = MDLabel(
            text=f'Prix unitaire : {FinancialEngine.format_money(unit_price)}',
            halign='center',
            font_style='Caption',
            bold=True,
            theme_text_color='Custom',
            text_color=(0.04, 0.58, 0.22, 1),
            size_hint_y=None,
            height=dp(18),
        )
        content.add_widget(price_lbl)

        qty_row = MDBoxLayout(orientation='horizontal', spacing=dp(10), size_hint_y=None, height=dp(58))
        btn_minus = self._ui_icon_pill('minus', (1, 0.93, 0.93, 1), (0.82, 0.12, 0.12, 1), size_dp=56, radius=12, icon_size='24sp', border_color=(0.94, 0.74, 0.74, 1), clickable=True)
        btn_minus.height = dp(58)

        qty_card = MDCard(
            orientation='vertical',
            size_hint_x=1,
            size_hint_y=None,
            height=dp(58),
            radius=[12],
            elevation=0,
            md_bg_color=(0.93, 0.99, 0.95, 1),
            line_color=(0.05, 0.62, 0.28, 1),
            line_width=1.3,
            padding=[dp(10), dp(4)],
        )
        self.qty_field = MDTextField(
            text='1',
            input_filter='float',
            halign='center',
            font_size='24sp',
            mode='line',
            active_line=False,
            line_color_normal=(0, 0, 0, 0),
            line_color_focus=(0, 0, 0, 0),
            pos_hint={'center_y': 0.5},
        )
        qty_card.add_widget(self.qty_field)
        self._bind_card_focus(qty_card, self.qty_field)
        btn_plus = self._ui_icon_pill('plus', (0.90, 0.98, 0.92, 1), (0.04, 0.58, 0.22, 1), size_dp=56, radius=12, icon_size='24sp', border_color=(0.68, 0.88, 0.74, 1), clickable=True)
        btn_plus.height = dp(58)

        qty_row.add_widget(btn_minus)
        qty_row.add_widget(qty_card)
        qty_row.add_widget(btn_plus)
        content.add_widget(qty_row)

        note_card = MDCard(
            orientation='horizontal',
            size_hint=(1, None),
            height=dp(62),
            radius=[12],
            elevation=0,
            md_bg_color=(0.96, 0.97, 0.99, 1),
            line_color=(0.86, 0.88, 0.93, 1),
            line_width=1,
            padding=[dp(12), dp(4), dp(10), dp(4)],
            spacing=dp(8),
        )
        note_card.add_widget(
            MDIcon(
                icon='note-text-outline',
                theme_text_color='Secondary',
                font_size='20sp',
                size_hint=(None, None),
                size=(dp(22), dp(22)),
                pos_hint={'center_y': 0.5},
            )
        )
        self.note_field = SmartTextField(
            hint_text='Note cuisine (optionnelle)',
            mode='line',
            active_line=False,
            line_color_normal=(0, 0, 0, 0),
            line_color_focus=(0, 0, 0, 0),
            pos_hint={'center_y': 0.5},
        )
        note_card.add_widget(self.note_field)
        self._bind_card_focus(note_card, self.note_field)
        content.add_widget(note_card)

        btn_add = self._ui_card_btn(
            f'AJOUTER ({FinancialEngine.format_money(unit_price)})',
            (0.04, 0.62, 0.25, 1),
            icon='check-circle-outline',
            size_hint_x=0.64,
            height=48,
            elevation=1,
            on_release=lambda x: self.confirm_add(product),
        )

        def _compute_preview(*_):
            q = FinancialEngine.to_decimal(self.qty_field.text or '1')
            eff_p = unit_price
            if specials and q > 0:
                sorted_sp = sorted(specials, key=lambda s: FinancialEngine.to_decimal(s.get('qty', s.get('quantity_threshold', 0))), reverse=True)
                for sp in sorted_sp:
                    thresh = FinancialEngine.to_decimal(sp.get('qty', sp.get('quantity_threshold', 0)))
                    if thresh > 0 and q >= thresh:
                        sp_p = FinancialEngine.to_decimal(sp.get('price', 0))
                        sp_t = str(sp.get('type', sp.get('price_type', 'UNIT'))).strip().upper()
                        eff_p = (sp_p / thresh) if sp_t == 'TOTAL' else sp_p
                        break
            btn_add._lbl.text = f'AJOUTER ({FinancialEngine.format_money(eff_p * q)})'

        def _delta_q(delta: int):
            cur = FinancialEngine.to_decimal(self.qty_field.text or '1') + Decimal(delta)
            if cur < Decimal('1'):
                cur = Decimal('1')
            self.qty_field.text = FinancialEngine.format_qty(cur)
            _compute_preview()

        btn_plus.bind(on_release=lambda x: _delta_q(1))
        btn_minus.bind(on_release=lambda x: _delta_q(-1))
        self.qty_field.bind(text=_compute_preview)

        btns = MDBoxLayout(orientation='horizontal', spacing=dp(10), size_hint=(1, None), height=dp(48))
        btns.add_widget(self._ui_card_btn('ANNULER', (0.92, 0.93, 0.95, 1), text_color=(0.35, 0.35, 0.4, 1), size_hint_x=0.36, height=48, on_release=lambda x: self.dialog_note.dismiss()))
        btns.add_widget(btn_add)
        content.add_widget(btns)

        self.dialog_note = MDDialog(title='', type='custom', content_cls=content, size_hint=(0.92, None), radius=[20, 20, 20, 20], buttons=[])
        self._fit_dialog(self.dialog_note, top_pad=14, side_pad=14, bottom_pad=12, spacer_top=0)
        self.dialog_note.open()

    def confirm_add(self, product: dict):
        now = time.time()
        if now - getattr(self, '_last_add_click_time', 0) < 0.4:
            return
        self._last_add_click_time = now

        qty = FinancialEngine.to_decimal(self.qty_field.text)
        original_unit_price = FinancialEngine.to_decimal(product.get('price', 0))
        valid, err_msg = FinancialEngine.validate_item_bounds(qty, original_unit_price)
        if not valid:
            self.notify(err_msg, 'error')
            return

        note = sanitize_note(self.note_field.get_value())
        specials = product.get('special_prices') or []
        unit_price = original_unit_price
        is_special = False
        if specials:
            sorted_specials = sorted(
                specials,
                key=lambda x: FinancialEngine.to_decimal(x.get('qty', x.get('quantity_threshold', 0))),
                reverse=True,
            )
            for sp in sorted_specials:
                thresh = FinancialEngine.to_decimal(sp.get('qty', sp.get('quantity_threshold', 0)))
                if thresh > 0 and qty >= thresh:
                    sp_price = FinancialEngine.to_decimal(sp.get('price', 0))
                    sp_type = str(sp.get('type', sp.get('price_type', 'UNIT'))).strip().upper()
                    unit_price = ((sp_price / thresh) if sp_type == 'TOTAL' else sp_price).quantize(Decimal('0.000001'), rounding=ROUND_HALF_UP)
                    is_special = True
                    break

        self.cart.append({
            'id': product['id'],
            'name': product['name'],
            'price': float(unit_price),
            'original_unit_price': float(original_unit_price),
            'addons_total': 0.0,
            'special_prices': specials,
            'is_special_price': is_special,
            'qty': float(FinancialEngine.quantize_qty(qty)),
            'note': note,
            'category': product.get('category', ''),
            'unique_id': time.time(),
        })
        if getattr(self, 'dialog_note', None):
            self.dialog_note.dismiss()
        self.update_cart_btn()
        self.notify('Article ajouté au panier', 'success')

    def update_cart_btn(self):
        try:
            total = FinancialEngine.calculate_cart_totals(self.cart)
            if getattr(self, 'lbl_cart_count', None):
                self.lbl_cart_count.text = f'PANIER ({len(self.cart)})'
            if getattr(self, 'lbl_cart_total', None):
                self.lbl_cart_total.text = FinancialEngine.format_money(total)
        except Exception:
            if getattr(self, 'lbl_cart_count', None):
                self.lbl_cart_count.text = 'PANIER (0)'
            if getattr(self, 'lbl_cart_total', None):
                self.lbl_cart_total.text = '0,00 DA'

    def _build_cart_screen(self):
        screen = MDScreen(name='cart')
        screen.md_bg_color = (0.95, 0.96, 0.98, 1)
        layout = MDBoxLayout(orientation='vertical')

        self.cart_toolbar = self._create_modern_header(
            'Panier',
            on_back=lambda x: self.back_to_order(),
            mode_icon='cart-check',
        )
        layout.add_widget(self.cart_toolbar)

        self.cart_scroll = MDScrollView(size_hint_y=1, bar_width=dp(4))
        self.cart_list_container = MDBoxLayout(
            orientation='vertical',
            adaptive_height=True,
            spacing=dp(10),
            padding=[dp(12), dp(10), dp(12), dp(14)],
        )
        self.cart_scroll.add_widget(self.cart_list_container)
        layout.add_widget(self.cart_scroll)

        footer_card = MDCard(
            orientation='vertical',
            size_hint_y=None,
            adaptive_height=True,
            padding=[dp(16), dp(14), dp(16), dp(14)],
            spacing=dp(10),
            radius=[22, 22, 0, 0],
            elevation=2,
            md_bg_color=(1, 1, 1, 1),
            line_color=(0.88, 0.90, 0.94, 1),
            line_width=1,
        )
        total_row = MDBoxLayout(orientation='horizontal', size_hint_y=None, height=dp(36))
        total_row.add_widget(MDLabel(text='TOTAL COMMANDE :', bold=True, font_style='Subtitle1', theme_text_color='Secondary', valign='middle'))
        self.lbl_cart_screen_total = MDLabel(text='0,00 DA', halign='right', valign='middle', font_style='H5', bold=True, theme_text_color='Primary')
        total_row.add_widget(self.lbl_cart_screen_total)
        footer_card.add_widget(total_row)

        self.btn_validate_cart = self._ui_card_btn(
            'CONFIRMER ET ENVOYER',
            (0.04, 0.62, 0.25, 1),
            icon='check-circle-outline',
            height=52,
            radius=14,
            font_size='15.5sp',
            elevation=2,
            on_release=self.send_order,
        )
        footer_card.add_widget(self.btn_validate_cart)
        layout.add_widget(footer_card)

        screen.add_widget(layout)
        return screen

    def open_cart_screen(self):
        if not self.cart:
            self._ui_info_dialog(
                title='Panier vide',
                message='Veuillez ajouter au moins un plat pour continuer.',
                icon='cart-off',
                accent_color=(0.88, 0.45, 0.0, 1),
                soft_bg=(1, 0.95, 0.88, 1),
                border_color=(0.94, 0.82, 0.64, 1),
                markup=False,
            )
            return
        self.refresh_cart_screen_items()
        self.sm.transition.direction = 'left'
        self.sm.current = 'cart'

    def back_to_order(self):
        self.sm.transition.direction = 'right'
        self.sm.current = 'order'

    def refresh_cart_screen_items(self):
        if not hasattr(self, 'cart_list_container'):
            return
        self.cart_list_container.clear_widgets()
        if self.current_table:
            t_name = self.current_table.get('name', '')
            sub = 'Table entière' if self.current_seat == 0 else f'Chaise {self.current_seat}'
            self.cart_toolbar.title = f'Panier ({len(self.cart)})'
            self.cart_toolbar.subtitle = self.fix_text(f'Table {t_name} • {sub}')
            self.cart_toolbar.md_bg_color = (0.04, 0.56, 0.45, 1)
            self.btn_validate_cart.md_bg_color = (0.04, 0.56, 0.45, 1)
            self.btn_validate_cart._lbl.text = 'ENVOYER EN CUISINE'
        else:
            self.cart_toolbar.title = f'Panier ({len(self.cart)})'
            self.cart_toolbar.subtitle = 'Vente Rapide (BV)'
            self.cart_toolbar.md_bg_color = (0.90, 0.44, 0.08, 1)
            self.btn_validate_cart.md_bg_color = (0.04, 0.62, 0.25, 1)
            self.btn_validate_cart._lbl.text = 'VALIDER LA VENTE'

        if not self.cart:
            self.cart_list_container.add_widget(MDLabel(text='Le panier est vide.', halign='center', theme_text_color='Hint', font_style='H6', size_hint_y=None, height=dp(120)))
            self.update_cart_totals_live()
            return

        for item in reversed(self.cart):
            self.cart_list_container.add_widget(CartItemCard(item, self))
        self.update_cart_totals_live()
        Clock.schedule_once(lambda dt: setattr(self.cart_scroll, 'scroll_y', 1.0), 0.05)

    def update_cart_totals_live(self):
        total = FinancialEngine.calculate_cart_totals(self.cart)
        if getattr(self, 'lbl_cart_screen_total', None):
            self.lbl_cart_screen_total.text = FinancialEngine.format_money(total)
        self.update_cart_btn()

    def remove_from_cart(self, item: dict, card_widget=None):
        idx = next((i for i, x in enumerate(self.cart) if x is item), None)
        if idx is None:
            try:
                idx = self.cart.index(item)
            except ValueError:
                return
        self.cart.pop(idx)

        container = getattr(self, 'cart_list_container', None)
        if container is not None:
            target = card_widget if (card_widget is not None and card_widget.parent is container) else None
            if target is None:
                for child in list(container.children):
                    if getattr(child, 'item', None) is item:
                        target = child
                        break
            if target is not None:
                Animation.cancel_all(target)
                container.remove_widget(target)

        if getattr(self, 'cart_toolbar', None):
            self.cart_toolbar.title = f'Panier ({len(self.cart)})'

        self.update_cart_totals_live()

        if not self.cart:
            if container is not None:
                container.clear_widgets()
            if getattr(self, 'sm', None) and self.sm.current == 'cart':
                self.back_to_order()

    def open_edit_note_dialog(self, item: dict, card_widget=None):
        if getattr(self, 'dialog_edit_note', None):
            try:
                self.dialog_edit_note.dismiss()
            except Exception:
                pass
        content = MDBoxLayout(orientation='vertical', spacing=dp(12), size_hint_y=None, adaptive_height=True, padding=[0, dp(4), 0, 0])
        note_card = MDCard(
            orientation='horizontal',
            size_hint=(1, None),
            height=dp(64),
            radius=[12],
            elevation=0,
            md_bg_color=(0.96, 0.97, 0.99, 1),
            line_color=(0.86, 0.88, 0.93, 1),
            line_width=1,
            padding=[dp(12), dp(4)],
            spacing=dp(8),
        )
        note_card.add_widget(MDIcon(icon='note-text-outline', theme_text_color='Secondary', font_size='20sp', size_hint=(None, None), size=(dp(22), dp(22)), pos_hint={'center_y': 0.5}))
        self.edit_note_field = SmartTextField(
            text=item.get('note', ''),
            hint_text='Note cuisine (optionnelle)',
            mode='line',
            active_line=False,
            line_color_normal=(0, 0, 0, 0),
            line_color_focus=(0, 0, 0, 0),
            pos_hint={'center_y': 0.5},
        )
        note_card.add_widget(self.edit_note_field)
        self._bind_card_focus(note_card, self.edit_note_field)
        content.add_widget(note_card)

        btns = MDBoxLayout(orientation='horizontal', spacing=dp(8), size_hint=(1, None), height=dp(46))
        btns.add_widget(self._ui_card_btn('ANNULER', (0.92, 0.93, 0.95, 1), text_color=(0.35, 0.35, 0.4, 1), size_hint_x=0.35, height=46, on_release=lambda x: self.dialog_edit_note.dismiss()))
        btns.add_widget(self._ui_icon_pill('trash-can-outline', (1, 0.93, 0.93, 1), (0.82, 0.14, 0.14, 1), on_release=lambda x: [setattr(self.edit_note_field, 'text', ''), self.edit_note_field.clear(), self.save_edited_note(item, card_widget)], border_color=(0.94, 0.78, 0.78, 1), size_dp=46, radius=12))
        btns.add_widget(self._ui_card_btn('ENREGISTRER', (0.04, 0.62, 0.25, 1), icon='check-circle-outline', size_hint_x=0.65, height=46, elevation=1, on_release=lambda x: self.save_edited_note(item, card_widget)))
        content.add_widget(btns)

        self.dialog_edit_note = MDDialog(title='Note cuisine', type='custom', content_cls=content, size_hint=(0.92, None), radius=[18, 18, 18, 18], buttons=[])
        self._fit_dialog(self.dialog_edit_note)
        self.dialog_edit_note.open()

    def save_edited_note(self, item: dict, card_widget=None):
        item['note'] = sanitize_note(self.edit_note_field.get_value())
        if getattr(self, 'dialog_edit_note', None):
            self.dialog_edit_note.dismiss()
        if card_widget:
            card_widget.refresh_card()
        else:
            self.refresh_cart_screen_items()

    def open_addons_dialog(self, item: dict, card_widget=None):
        now = time.time()
        if now - getattr(self, '_last_addons_tap_ts', 0) < 0.45:
            return
        self._last_addons_tap_ts = now

        product_id = item['id']
        raw_cat = item.get('category')
        category_name = str(raw_cat).strip() if raw_cat is not None else ''
        if not category_name or category_name.lower() == 'none':
            prod = next((p for p in self.all_products if str(p.get('id')) == str(product_id)), None)
            prod_cat = prod.get('category') if prod else None
            category_name = str(prod_cat).strip() if prod_cat is not None else ''
        if not category_name or category_name.lower() == 'none':
            category_name = 'General'

        key_product = f'addons_prod_{product_id}'
        key_category = f'addons_cat_{category_name}'

        def try_offline_lookup() -> bool:
            if self.cache_store.exists(key_product):
                self._show_addons_popup(item, self.cache_store.get(key_product)['data'], card_widget)
                return True
            if self.cache_store.exists(key_category):
                self._show_addons_popup(item, self.cache_store.get(key_category)['data'], card_widget)
                return True
            return False

        if not self.is_server_reachable:
            if not try_offline_lookup():
                self._show_no_addons_dialog(item, offline_missing=True, category_name=category_name)
            return

        encoded_cat = urllib.parse.quote(category_name)
        url = f'{self.api_base}/api/addons?product_id={product_id}&category={encoded_cat}'
        headers = ApiClient.build_headers()

        def _worker():
            try:
                resp = requests.get(url, headers=headers, timeout=8, verify=False)
                if resp.status_code == 200:
                    addons_data = resp.json()
                    if not isinstance(addons_data, list):
                        addons_data = []
                    Clock.schedule_once(lambda dt: [
                        self.cache_store.put(key_product, data=addons_data),
                        self.cache_store.put(key_category, data=addons_data) if addons_data else None,
                        self._show_addons_popup(item, addons_data, card_widget),
                    ], 0)
                    return
                if resp.status_code == 404:
                    Clock.schedule_once(lambda dt: [
                        self.cache_store.put(key_product, data=[]),
                        self._show_no_addons_dialog(item),
                    ], 0)
                    return
                raise Exception(f'HTTP {resp.status_code}')
            except Exception:
                Clock.schedule_once(
                    lambda dt: None if try_offline_lookup() else self._show_no_addons_dialog(item, offline_missing=True, category_name=category_name),
                    0,
                )

        threading.Thread(target=_worker, daemon=True).start()

    def _show_no_addons_dialog(self, item: dict, offline_missing: bool = False, category_name: str = ''):
        if getattr(self, 'addons_dialog', None):
            try:
                self.addons_dialog.dismiss()
            except Exception:
                pass
        prod_name = self.fix_text(str(item.get('name', '') or ''))
        if offline_missing:
            title = 'Suppléments indisponibles'
            msg = (
                f"Aucun supplément trouvé en cache pour : {self.fix_text(category_name)}.\n"
                f"Connectez-vous au serveur pour vérifier les suppléments de :\n{prod_name}"
            )
            icon_name = 'wifi-off'
        else:
            title = 'Aucun supplément'
            msg = f"Il n'y a aucun supplément disponible pour cet article :\n{prod_name}"
            icon_name = 'playlist-remove'

        self.addons_dialog = self._ui_info_dialog(
            title=title,
            message=msg,
            button_text='COMPRIS',
            icon=icon_name,
            accent_color=(0.88, 0.45, 0.0, 1),
            soft_bg=(1, 0.96, 0.90, 1),
            border_color=(0.94, 0.82, 0.64, 1),
            markup=False,
        )

    def _show_addons_popup(self, item: dict, addons_list: list, card_widget=None):
        if not addons_list:
            self._show_no_addons_dialog(item)
            return
        if getattr(self, 'addons_dialog', None):
            try:
                self.addons_dialog.dismiss()
            except Exception:
                pass

        from kivy.graphics import Color, Line, RoundedRectangle

        sorted_addons = sorted(
            addons_list,
            key=lambda a: str(a.get('name', '') or '').strip().lower(),
        )

        current_name = str(item.get('name', '') or '').strip()
        raw_parts = [p.strip() for p in current_name.split(' + ') if p.strip()]
        base_part = raw_parts[0] if raw_parts else current_name
        extra_parts = raw_parts[1:]

        managed_names_lower = {str(a.get('name', '') or '').strip().lower() for a in sorted_addons}
        unmanaged_parts = [seg for seg in extra_parts if seg.lower() not in managed_names_lower]

        old_counts = {}
        staged_counts = {}
        addons_by_key = {}
        for idx_a, addon in enumerate(sorted_addons):
            a_name = str(addon.get('name', '') or '').strip()
            a_name_low = a_name.lower()
            a_key = str(addon.get('id', f'name_{idx_a}_{a_name}'))
            addons_by_key[a_key] = addon
            cnt_init = sum(1 for seg in extra_parts if seg.lower() == a_name_low)
            old_counts[a_key] = cnt_init
            if cnt_init > 0:
                staged_counts[a_key] = cnt_init

        class _AddonActionBtn(MDFloatLayout):
            def __init__(self, icon_name, bg_col, border_col, icon_col, size_dp=38, radius=10, icon_size='19sp', on_tap=None, **kwargs):
                super().__init__(size_hint=(None, None), size=(dp(size_dp), dp(size_dp)), **kwargs)
                self._bg_col = bg_col
                self._radius = dp(radius)
                self._on_tap = on_tap
                self._touch_start = None
                with self.canvas.before:
                    self._c_bg = Color(*bg_col)
                    self._r_bg = RoundedRectangle(pos=self.pos, size=self.size, radius=[self._radius])
                    self._c_bd = Color(*border_col)
                    self._l_bd = Line(rounded_rectangle=(self.x, self.y, self.width, self.height, self._radius), width=1.1)
                self.bind(pos=self._sync_canvas, size=self._sync_canvas)
                self._ico = MDIcon(
                    icon=icon_name,
                    theme_text_color='Custom',
                    text_color=icon_col,
                    font_size=icon_size,
                    size_hint=(None, None),
                    size=(dp(22), dp(22)),
                    halign='center',
                    valign='middle',
                    pos_hint={'center_x': 0.5, 'center_y': 0.5},
                )
                self.add_widget(self._ico)

            def _sync_canvas(self, *_):
                self._r_bg.pos = self.pos
                self._r_bg.size = self.size
                self._l_bd.rounded_rectangle = (self.x, self.y, self.width, self.height, self._radius)

            def on_touch_down(self, touch):
                if self.disabled or self.opacity == 0 or not self.collide_point(*touch.pos):
                    return False
                self._touch_start = touch.pos
                self._c_bg.rgba = (self._bg_col[0] * 0.90, self._bg_col[1] * 0.90, self._bg_col[2] * 0.90, 1)
                touch.grab(self)
                return True

            def on_touch_move(self, touch):
                if touch.grab_current is self:
                    if self._touch_start and (abs(touch.x - self._touch_start[0]) > dp(14) or abs(touch.y - self._touch_start[1]) > dp(14)):
                        self._touch_start = None
                        self._c_bg.rgba = self._bg_col
                    return True
                return False

            def on_touch_up(self, touch):
                if touch.grab_current is not self:
                    return False
                touch.ungrab(self)
                self._c_bg.rgba = self._bg_col
                start = self._touch_start
                self._touch_start = None
                if start and abs(touch.x - start[0]) <= dp(14) and abs(touch.y - start[1]) <= dp(14) and self.collide_point(*touch.pos):
                    if self._on_tap:
                        self._on_tap()
                return True

        class _AddonRowCard(MDBoxLayout):
            def __init__(self, on_card_tap, action_btns, **kwargs):
                super().__init__(**kwargs)
                self._on_card_tap = on_card_tap
                self._action_btns = action_btns
                self._touch_start = None
                self._base_bg = (0.985, 0.99, 1.0, 1)
                self._base_bd = (0.87, 0.89, 0.94, 1)
                self._bd_width = 1.1
                with self.canvas.before:
                    self._c_bg = Color(*self._base_bg)
                    self._r_bg = RoundedRectangle(pos=self.pos, size=self.size, radius=[dp(13)])
                    self._c_bd = Color(*self._base_bd)
                    self._l_bd = Line(rounded_rectangle=(self.x, self.y, self.width, self.height, dp(13)), width=self._bd_width)
                self.bind(pos=self._sync_canvas, size=self._sync_canvas)

            def _sync_canvas(self, *_):
                self._r_bg.pos = self.pos
                self._r_bg.size = self.size
                self._l_bd.width = self._bd_width
                self._l_bd.rounded_rectangle = (self.x, self.y, self.width, self.height, dp(13))

            def set_visual_style(self, bg_col, bd_col, bd_width):
                self._base_bg = bg_col
                self._base_bd = bd_col
                self._bd_width = bd_width
                self._c_bg.rgba = bg_col
                self._c_bd.rgba = bd_col
                self._l_bd.width = bd_width

            def on_touch_down(self, touch):
                if self.disabled or not self.collide_point(*touch.pos):
                    return False
                for b in self._action_btns:
                    if not b.disabled and b.opacity > 0 and b.collide_point(*touch.pos):
                        return b.on_touch_down(touch)
                self._touch_start = touch.pos
                self._c_bg.rgba = (0.86, 0.94, 1.0, 1)
                touch.grab(self)
                return True

            def on_touch_move(self, touch):
                if touch.grab_current is self:
                    if self._touch_start and (abs(touch.x - self._touch_start[0]) > dp(14) or abs(touch.y - self._touch_start[1]) > dp(14)):
                        self._touch_start = None
                        self._c_bg.rgba = self._base_bg
                    return True
                return False

            def on_touch_up(self, touch):
                if touch.grab_current is not self:
                    return False
                touch.ungrab(self)
                start = self._touch_start
                self._touch_start = None
                self._c_bg.rgba = self._base_bg
                if start and abs(touch.x - start[0]) <= dp(14) and abs(touch.y - start[1]) <= dp(14) and self.collide_point(*touch.pos):
                    if self._on_card_tap:
                        self._on_card_tap()
                return True

        content = MDBoxLayout(
            orientation='vertical',
            spacing=dp(10),
            size_hint_y=None,
            adaptive_height=True,
            padding=[0, 0, 0, dp(2)],
        )

        hdr_row = MDBoxLayout(orientation='horizontal', size_hint_y=None, adaptive_height=True, spacing=dp(10))
        hdr_row.add_widget(
            self._ui_icon_pill(
                'plus-circle-outline',
                (1, 0.94, 0.86, 1),
                (0.86, 0.42, 0.0, 1),
                size_dp=42,
                radius=12,
                icon_size='23sp',
                border_color=(0.95, 0.82, 0.64, 1),
            )
        )
        hdr_txt = MDBoxLayout(orientation='vertical', size_hint_x=1, adaptive_height=True, spacing=dp(2), pos_hint={'center_y': 0.5})
        hdr_txt.add_widget(
            MDLabel(
                text='Suppléments',
                font_style='H6',
                bold=True,
                theme_text_color='Primary',
                size_hint_y=None,
                height=dp(24),
            )
        )
        sub_lbl = self._ui_wrap_label(
            self.fix_text(base_part),
            font_style='Caption',
            bold=True,
            theme_color='Secondary',
            min_h=16,
        )
        sub_lbl.max_lines = 2
        hdr_txt.add_widget(sub_lbl)
        hdr_row.add_widget(hdr_txt)
        content.add_widget(hdr_row)
        content.add_widget(MDSeparator(height=dp(1), color=(0.89, 0.91, 0.94, 1)))

        hint_lbl = MDLabel(
            text='TOUCHEZ POUR AJOUTER (x2 x3 ...)',
            font_style='Caption',
            bold=True,
            theme_text_color='Secondary',
            halign='center',
            size_hint_y=None,
            height=dp(18),
        )
        content.add_widget(hint_lbl)

        est_rows_h = len(sorted_addons) * dp(66) + max(0, len(sorted_addons) - 1) * dp(8) + dp(8)
        max_scroll_h = min(dp(360), Window.height * 0.46)
        scroll_h = min(max_scroll_h, max(dp(68), est_rows_h))
        scroll = MDScrollView(size_hint_y=None, height=scroll_h, bar_width=0, do_scroll_y=False, scroll_distance=dp(10), scroll_timeout=120)
        list_layout = MDBoxLayout(orientation='vertical', adaptive_height=True, spacing=dp(8), padding=[dp(2), dp(2), dp(2), dp(4)])

        def _sync_scroll(*_):
            can_scroll = list_layout.height > (scroll.height + dp(2))
            scroll.do_scroll_y = can_scroll
            scroll.bar_width = dp(3) if can_scroll else 0
            if not can_scroll:
                scroll.scroll_y = 1.0

        list_layout.bind(height=_sync_scroll)
        scroll.bind(height=_sync_scroll)

        summary_card = MDCard(
            orientation='horizontal',
            size_hint=(1, None),
            height=dp(36),
            radius=[10],
            elevation=0,
            md_bg_color=(0.95, 0.96, 0.98, 1),
            line_color=(0.86, 0.88, 0.93, 1),
            line_width=1,
            padding=[dp(10), 0],
        )
        summary_lbl = MDLabel(
            text='Aucun supplément sélectionné',
            font_style='Caption',
            bold=True,
            theme_text_color='Secondary',
            halign='center',
            valign='middle',
        )
        summary_card.add_widget(summary_lbl)

        row_updaters = {}

        def _refresh_summary():
            total_cnt = sum(staged_counts.values())
            total_extra = Decimal('0.00')
            for k, c in staged_counts.items():
                if c > 0 and k in addons_by_key:
                    total_extra += FinancialEngine.to_decimal(addons_by_key[k].get('price', 0)) * Decimal(c)
            if total_cnt > 0:
                extra_txt = 'Gratuit' if total_extra <= 0 else f'+{FinancialEngine.format_money(total_extra)}'
                summary_card.md_bg_color = (0.90, 0.98, 0.92, 1)
                summary_card.line_color = (0.62, 0.88, 0.70, 1)
                summary_lbl.theme_text_color = 'Custom'
                summary_lbl.text_color = (0.04, 0.50, 0.19, 1)
                summary_lbl.text = f'Sélection : {total_cnt} supplément(s)  |  {extra_txt}'
                btn_clear_all.disabled = False
                btn_clear_all.opacity = 1.0
            else:
                summary_card.md_bg_color = (0.95, 0.96, 0.98, 1)
                summary_card.line_color = (0.86, 0.88, 0.93, 1)
                summary_lbl.theme_text_color = 'Secondary'
                summary_lbl.text = 'Aucun supplément sélectionné'
                btn_clear_all.disabled = True
                btn_clear_all.opacity = 0.45

        def _step_addon(a_key: str, delta: int):
            cur = int(staged_counts.get(a_key, 0) or 0)
            nxt = cur + delta
            if nxt <= 0:
                staged_counts.pop(a_key, None)
            elif nxt <= 50:
                staged_counts[a_key] = nxt
            else:
                return
            if a_key in row_updaters:
                row_updaters[a_key]()
            _refresh_summary()

        def _remove_addon(a_key: str):
            if a_key in staged_counts:
                staged_counts.pop(a_key, None)
                if a_key in row_updaters:
                    row_updaters[a_key]()
                _refresh_summary()

        def _clear_all():
            if not staged_counts:
                return
            affected = list(staged_counts.keys())
            staged_counts.clear()
            for a_key in affected:
                if a_key in row_updaters:
                    row_updaters[a_key]()
            _refresh_summary()

        btn_clear_all = _AddonActionBtn(
            'trash-can-outline',
            (1, 0.93, 0.93, 1),
            (0.94, 0.78, 0.78, 1),
            (0.82, 0.14, 0.14, 1),
            size_dp=46,
            radius=12,
            icon_size='20sp',
            on_tap=_clear_all,
        )

        for idx_a, addon in enumerate(sorted_addons):
            addon_name = str(addon.get('name', '') or '').strip()
            a_key = str(addon.get('id', f'name_{idx_a}_{addon_name}'))
            unit_price = float(addon.get('price', 0) or 0)

            btn_minus = _AddonActionBtn(
                'minus',
                (1, 0.96, 0.86, 1),
                (0.94, 0.80, 0.50, 1),
                (0.76, 0.44, 0.0, 1),
                size_dp=36,
                radius=10,
                icon_size='19sp',
                on_tap=lambda k=a_key: _step_addon(k, -1),
                pos_hint={'center_y': 0.5},
            )
            btn_del = _AddonActionBtn(
                'trash-can-outline',
                (1, 0.91, 0.91, 1),
                (0.94, 0.72, 0.72, 1),
                (0.82, 0.14, 0.14, 1),
                size_dp=36,
                radius=10,
                icon_size='18sp',
                on_tap=lambda k=a_key: _remove_addon(k),
                pos_hint={'center_y': 0.5},
            )

            card = _AddonRowCard(
                on_card_tap=lambda k=a_key: _step_addon(k, 1),
                action_btns=(btn_minus, btn_del),
                orientation='horizontal',
                size_hint=(1, None),
                height=dp(66),
                padding=[dp(10), dp(6)],
                spacing=dp(10),
            )

            left_badge = MDFloatLayout(size_hint=(None, None), size=(dp(36), dp(36)), pos_hint={'center_y': 0.5})
            with left_badge.canvas.before:
                c_lb_bg = Color(0.90, 0.98, 0.92, 1)
                r_lb_bg = RoundedRectangle(pos=left_badge.pos, size=left_badge.size, radius=[dp(10)])

            def _sync_lb(inst, val, rect=r_lb_bg):
                rect.pos = inst.pos
                rect.size = inst.size

            left_badge.bind(pos=_sync_lb, size=_sync_lb)

            badge_ico = MDIcon(
                icon='plus-circle-outline',
                theme_text_color='Custom',
                text_color=(0.04, 0.58, 0.22, 1),
                font_size='20sp',
                size_hint=(None, None),
                size=(dp(22), dp(22)),
                halign='center',
                valign='middle',
                pos_hint={'center_x': 0.5, 'center_y': 0.5},
            )
            badge_cnt_lbl = MDLabel(
                text='',
                font_size='13sp',
                bold=True,
                theme_text_color='Custom',
                text_color=(1, 1, 1, 1),
                halign='center',
                valign='middle',
                pos_hint={'center_x': 0.5, 'center_y': 0.5},
                opacity=0,
            )
            left_badge.add_widget(badge_ico)
            left_badge.add_widget(badge_cnt_lbl)
            card.add_widget(left_badge)

            mid_box = MDBoxLayout(orientation='vertical', size_hint_x=1, size_hint_y=1, spacing=dp(2), padding=[0, dp(2)])
            name_w = MDLabel(
                text=self.fix_text(addon_name),
                font_name='ArabicFont',
                font_style='Subtitle2',
                bold=True,
                theme_text_color='Custom',
                text_color=(0.1, 0.12, 0.16, 1),
                halign='left',
                valign='middle',
                max_lines=2,
                shorten=True,
                shorten_from='right',
                size_hint_y=1,
            )
            name_w.bind(size=lambda inst, val: setattr(inst, 'text_size', val))

            price_lbl = MDLabel(
                text='Gratuit' if unit_price == 0 else f'+{FinancialEngine.format_money(unit_price)}',
                font_name='ArabicFont',
                font_style='Caption',
                font_size='12.5sp',
                bold=True,
                theme_text_color='Custom',
                text_color=(0.09, 0.44, 0.84, 1),
                halign='left',
                valign='middle',
                size_hint_y=None,
                height=dp(18),
            )
            mid_box.add_widget(name_w)
            mid_box.add_widget(price_lbl)
            card.add_widget(mid_box)

            ctrls_box = MDBoxLayout(
                orientation='horizontal',
                size_hint=(None, None),
                size=(dp(78), dp(36)),
                spacing=dp(6),
                pos_hint={'center_y': 0.5},
            )
            ctrls_box.add_widget(btn_minus)
            ctrls_box.add_widget(btn_del)
            card.add_widget(ctrls_box)

            def _make_updater(ak=a_key, up=unit_price, c_card=card, lb_col=c_lb_bg, bi=badge_ico, bcl=badge_cnt_lbl, nw=name_w, pl=price_lbl, cb=ctrls_box, bm=btn_minus, bd=btn_del):
                def _update():
                    cnt = int(staged_counts.get(ak, 0) or 0)
                    if cnt > 0:
                        c_card.set_visual_style((0.90, 0.98, 0.92, 1), (0.04, 0.62, 0.25, 0.70), 1.5)
                        lb_col.rgba = (0.04, 0.58, 0.22, 1) if cnt == 1 else (0.02, 0.46, 0.17, 1)
                        bi.opacity = 0
                        bcl.text = f'×{cnt}'
                        bcl.opacity = 1
                        nw.text_color = (0.04, 0.36, 0.14, 1)
                        tot_p = up * cnt
                        pl.text = 'Gratuit' if tot_p <= 0 else f'+{FinancialEngine.format_money(tot_p)}'
                        pl.text_color = (0.04, 0.54, 0.20, 1)
                        cb.width = dp(78)
                        cb.opacity = 1
                        bm.disabled = False
                        bm.opacity = 1
                        bd.disabled = False
                        bd.opacity = 1
                    else:
                        c_card.set_visual_style((0.985, 0.99, 1.0, 1), (0.87, 0.89, 0.94, 1), 1.1)
                        lb_col.rgba = (0.90, 0.98, 0.92, 1)
                        bi.opacity = 1
                        bcl.opacity = 0
                        nw.text_color = (0.1, 0.12, 0.16, 1)
                        pl.text = 'Gratuit' if up == 0 else f'+{FinancialEngine.format_money(up)}'
                        pl.text_color = (0.09, 0.44, 0.84, 1)
                        cb.width = 0
                        cb.opacity = 0
                        bm.disabled = True
                        bm.opacity = 0
                        bd.disabled = True
                        bd.opacity = 0

                return _update

            updater_fn = _make_updater()
            row_updaters[a_key] = updater_fn
            updater_fn()
            list_layout.add_widget(card)

        scroll.add_widget(list_layout)
        content.add_widget(scroll)
        content.add_widget(summary_card)

        def _confirm_addons(*_):
            if 'original_unit_price' not in item:
                item['original_unit_price'] = float(item.get('price', 0) or 0)
            if 'addons_total' not in item:
                item['addons_total'] = 0.0

            price_delta = 0.0
            new_addon_segments = []
            for idx_a, addon in enumerate(sorted_addons):
                a_name = str(addon.get('name', '') or '').strip()
                a_key = str(addon.get('id', f'name_{idx_a}_{a_name}'))
                a_price = float(addon.get('price', 0) or 0)
                old_c = int(old_counts.get(a_key, 0) or 0)
                new_c = max(0, int(staged_counts.get(a_key, 0) or 0))
                delta = new_c - old_c
                if delta != 0:
                    price_delta += delta * a_price
                for _ in range(new_c):
                    new_addon_segments.append(a_name)

            new_name = ' + '.join([base_part] + unmanaged_parts + new_addon_segments)
            cur_price = float(item.get('price', 0) or 0)
            new_price = round(max(0.0, cur_price + price_delta), 6)
            if FinancialEngine.to_decimal(new_price) >= MAX_AMOUNT_LIMIT:
                self.notify('Prix total hors limites autorisées.', 'error')
                return

            cur_addons_total = float(item.get('addons_total', 0) or 0)
            new_addons_total = cur_addons_total + price_delta
            if new_addons_total >= 0:
                item['addons_total'] = round(new_addons_total, 2)
            else:
                shortfall = -new_addons_total
                item['addons_total'] = 0.0
                item['original_unit_price'] = round(max(0.0, float(item['original_unit_price']) - shortfall), 6)

            item['name'] = new_name
            item['price'] = new_price

            if getattr(self, 'addons_dialog', None):
                try:
                    self.addons_dialog.dismiss()
                except Exception:
                    pass
                self.addons_dialog = None

            if card_widget:
                card_widget.refresh_card()
                self.update_cart_totals_live()
            else:
                self.refresh_cart_screen_items()
            self.notify('Suppléments mis à jour ✅', 'success')

        btns_row = MDBoxLayout(orientation='horizontal', spacing=dp(8), size_hint=(1, None), height=dp(46))
        btns_row.add_widget(
            self._ui_card_btn(
                'FERMER',
                (0.92, 0.93, 0.95, 1),
                text_color=(0.35, 0.35, 0.4, 1),
                size_hint_x=0.34,
                height=46,
                on_release=lambda x: self.addons_dialog.dismiss() if getattr(self, 'addons_dialog', None) else None,
            )
        )
        btns_row.add_widget(btn_clear_all)
        btns_row.add_widget(
            self._ui_card_btn(
                'VALIDER',
                (0.04, 0.62, 0.25, 1),
                icon='check-circle-outline',
                size_hint_x=0.66,
                height=46,
                elevation=1,
                on_release=_confirm_addons,
            )
        )
        content.add_widget(btns_row)

        _refresh_summary()

        self.addons_dialog = MDDialog(
            title='',
            type='custom',
            content_cls=content,
            size_hint=(0.94, None),
            radius=[20, 20, 20, 20],
            buttons=[],
        )
        self._fit_dialog(self.addons_dialog, top_pad=14, side_pad=14, bottom_pad=12, spacer_top=0)
        self.addons_dialog.open()
        Clock.schedule_once(_sync_scroll, 0.05)

    def toggle_addon(self, item: dict, addon: dict, dialog, card_widget=None, action: str = 'add'):
        if dialog:
            try:
                dialog.dismiss()
            except Exception:
                pass
        if getattr(self, 'addons_dialog', None) is dialog:
            self.addons_dialog = None

        addon_name = str(addon['name']).strip()
        addon_price = float(addon['price'] or 0)
        if 'original_unit_price' not in item:
            item['original_unit_price'] = float(item.get('price', 0) or 0)
        if 'addons_total' not in item:
            item['addons_total'] = 0.0

        current_name = str(item.get('name', '')).strip()
        suffix = f' + {addon_name}'

        if action == 'remove':
            parts = [p.strip() for p in current_name.split(' + ') if p.strip()]
            removed = False
            for idx in range(len(parts) - 1, 0, -1):
                if parts[idx].lower() == addon_name.lower():
                    parts.pop(idx)
                    removed = True
                    break
            if not removed:
                return
            item['name'] = ' + '.join(parts)
            cur_addons_total = float(item.get('addons_total', 0) or 0)
            if cur_addons_total >= addon_price:
                item['addons_total'] = round(cur_addons_total - addon_price, 2)
            else:
                shortfall = addon_price - cur_addons_total
                item['addons_total'] = 0.0
                item['original_unit_price'] = round(max(0.0, float(item['original_unit_price']) - shortfall), 6)
            item['price'] = round(max(0.0, float(item['price']) - addon_price), 6)
            self.notify(f'Supplément retiré : {addon_name}', 'info')
        else:
            new_price = round(float(item.get('price', 0) or 0) + addon_price, 6)
            if FinancialEngine.to_decimal(new_price) >= MAX_AMOUNT_LIMIT:
                self.notify('Prix total hors limites autorisées.', 'error')
                return
            item['name'] = f'{current_name}{suffix}' if current_name else addon_name
            item['addons_total'] = round(float(item.get('addons_total', 0) or 0) + addon_price, 2)
            item['price'] = new_price
            self.notify(f'Supplément ajouté : {addon_name}', 'success')

        if card_widget:
            card_widget.refresh_card()
            self.update_cart_totals_live()
        else:
            self.refresh_cart_screen_items()

    def send_order(self, instance=None):
        if not self.cart:
            self.notify('Le panier est vide, envoi impossible', 'warning')
            return
        if self.current_table:
            self.execute_send_order()
        else:
            self.show_client_info_dialog()

    def show_client_info_dialog(self):
        if getattr(self, 'dialog_vr_info', None):
            try:
                self.dialog_vr_info.dismiss()
            except Exception:
                pass
        content = MDBoxLayout(orientation='vertical', spacing=dp(12), size_hint_y=None, adaptive_height=True, padding=[0, dp(4), 0, 0])
        card_fields = self._ui_section_card((0.97, 0.98, 0.99, 1), (0.88, 0.90, 0.94, 1), 'lightning-bolt', 'Vente Rapide (Optionnel)')

        ph_card = MDCard(orientation='horizontal', size_hint=(1, None), height=dp(60), radius=[10], elevation=0, md_bg_color=(1, 1, 1, 1), line_color=(0.86, 0.88, 0.93, 1), line_width=1, padding=[dp(10), dp(4)], spacing=dp(8))
        ph_card.add_widget(MDIcon(icon='phone', theme_text_color='Secondary', font_size='20sp', size_hint_x=None, width=dp(22), pos_hint={'center_y': 0.5}))
        self.vr_phone_field = SmartTextField(hint_text='Téléphone (Optionnel)', input_type='tel', mode='line', active_line=False, line_color_normal=(0, 0, 0, 0), line_color_focus=(0, 0, 0, 0), pos_hint={'center_y': 0.5})
        ph_card.add_widget(self.vr_phone_field)
        self._bind_card_focus(ph_card, self.vr_phone_field)

        ad_card = MDCard(orientation='horizontal', size_hint=(1, None), height=dp(60), radius=[10], elevation=0, md_bg_color=(1, 1, 1, 1), line_color=(0.86, 0.88, 0.93, 1), line_width=1, padding=[dp(10), dp(4)], spacing=dp(8))
        ad_card.add_widget(MDIcon(icon='map-marker', theme_text_color='Secondary', font_size='20sp', size_hint_x=None, width=dp(22), pos_hint={'center_y': 0.5}))
        self.vr_address_field = SmartTextField(hint_text='Adresse livraison (Optionnelle)', mode='line', active_line=False, line_color_normal=(0, 0, 0, 0), line_color_focus=(0, 0, 0, 0), pos_hint={'center_y': 0.5})
        ad_card.add_widget(self.vr_address_field)
        self._bind_card_focus(ad_card, self.vr_address_field)

        card_fields.add_widget(ph_card)
        card_fields.add_widget(ad_card)
        content.add_widget(card_fields)

        btns = MDBoxLayout(orientation='horizontal', spacing=dp(10), size_hint=(1, None), height=dp(48))
        btns.add_widget(self._ui_card_btn('ANNULER', (0.92, 0.93, 0.95, 1), text_color=(0.35, 0.35, 0.4, 1), size_hint_x=0.38, on_release=lambda x: self.dialog_vr_info.dismiss()))
        btns.add_widget(self._ui_card_btn('VALIDER', (0.04, 0.62, 0.25, 1), icon='check-circle-outline', size_hint_x=0.62, elevation=1, on_release=self.execute_send_order))
        content.add_widget(btns)

        self.dialog_vr_info = MDDialog(title='Informations Client', type='custom', content_cls=content, size_hint=(0.92, None), radius=[18, 18, 18, 18], buttons=[])
        self._fit_dialog(self.dialog_vr_info)
        self.dialog_vr_info.open()

    def execute_send_order(self, instance=None):
        if self.is_sending_order:
            return
        self.is_sending_order = True

        if getattr(self, 'dialog_vr_info', None):
            self.dialog_vr_info.dismiss()

        order_number = None
        if not self.current_table:
            phone = self.vr_phone_field.get_value().strip() if getattr(self, 'vr_phone_field', None) else ''
            address = self.vr_address_field.get_value().strip() if getattr(self, 'vr_address_field', None) else ''
            if phone or address:
                order_number = f'PH:{phone}|AD:{address[:80]}'

        clean_items = [
            {
                'id': int(item['id']),
                'name': str(item.get('name', '')).strip(),
                'price': round(float(item.get('price', 0) or 0), 6),
                'qty': float(FinancialEngine.quantize_qty(item.get('qty', 1))),
                'note': str(item.get('note', '') or '').strip(),
                'is_special_price': bool(item.get('is_special_price', False)),
            }
            for item in self.cart
        ]

        timestamp_str = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        user_name_val = (self.current_user_name or 'Mobile').strip()

        if self.current_table:
            payload = {
                'table_id': int(self.current_table['id']),
                'seat_number': int(self.current_seat),
                'items': clean_items,
                'user_name': user_name_val,
                'timestamp': timestamp_str,
                'doc_type': DOC_BT,
                'table_name': self.current_table.get('name', ''),
                'print_on_server': False,
            }
            offline_key = f"offline_{int(self.current_table['id'])}_{int(self.current_seat)}"
            cached_cart_key = f"cart_{int(self.current_table['id'])}_{int(self.current_seat)}"
        else:
            payload = {
                'table_id': None,
                'seat_number': 0,
                'items': clean_items,
                'user_name': user_name_val,
                'timestamp': timestamp_str,
                'doc_type': DOC_BV,
                'order_number': order_number,
                'server_id': None,
                'print_on_server': False,
            }
            offline_key = f'offline_vr_{int(time.time() * 1000)}'
            cached_cart_key = None

        def _close_order_screens():
            Window.release_all_keyboards()
            for d_attr in ('dialog_vr_info', 'dialog_chairs', 'dialog_note', 'dialog_edit_note', 'addons_dialog'):
                dlg = getattr(self, d_attr, None)
                if dlg:
                    try:
                        dlg.dismiss()
                    except Exception:
                        pass
            was_table_order = self.current_table is not None
            self.cart = []
            self.current_table = None
            self.current_seat = 0
            self.current_editing_server_id = None
            self.current_editing_date = None
            self.update_cart_btn()
            if self.sm.current in ('cart', 'order'):
                self.sm.transition.direction = 'right'
                if was_table_order or not self.is_admin_mode:
                    self.update_tables_header()
                    self.sm.current = 'tables'
                    self._last_tables_sig = None
                    if self.cache_store.exists('tables'):
                        self.update_tables(None, self.cache_store.get('tables')['data'])
                    if self.is_server_reachable and not self.is_offline_mode:
                        Clock.schedule_once(lambda dt: self.fetch_tables(manual=True), 0.15)
                    self.start_refresh()
                else:
                    self.sm.current = 'dashboard'
                    self.start_admin_auto_refresh()

        if not self.is_server_reachable or self.is_offline_mode:
            self.offline_store.put(offline_key, order_data=payload, synced=False, sync_timestamp=0)
            self.is_sending_order = False
            _close_order_screens()
            self.notify('Sauvegardé hors ligne', 'warning')
            return

        url = f'{self.api_base}/api/submit_order'
        headers = ApiClient.build_headers()
        self.notify('Envoi de la commande...', 'info')

        def _worker():
            try:
                resp = requests.post(url, json=payload, headers=headers, timeout=(4, 12), verify=False)
                try:
                    res_data = resp.json()
                except Exception:
                    res_data = {'message': resp.text[:200]}

                def _on_response(dt):
                    self.is_sending_order = False
                    if resp.status_code == 200 and isinstance(res_data, dict) and res_data.get('status') == 'success':
                        if self.offline_store.exists(offline_key):
                            try:
                                self.offline_store.delete(offline_key)
                            except Exception:
                                pass
                        if cached_cart_key:
                            try:
                                self.cache_store.put(cached_cart_key, items=clean_items)
                            except Exception:
                                pass
                        _close_order_screens()
                        self.notify('Commande transmise avec succès ✅', 'success')
                    elif resp.status_code in (400, 403, 404) or (isinstance(res_data, dict) and res_data.get('status') == 'error'):
                        err_msg = res_data.get('message') if isinstance(res_data, dict) and res_data.get('message') else f'Erreur serveur ({resp.status_code})'
                        self.show_server_error_dialog('Refus du serveur', ServerProtocol.translate_server_error_fr(str(err_msg)))
                    else:
                        if resp.status_code in (502, 503, 504):
                            self.is_server_reachable = False
                            self.is_offline_mode = True
                        self.offline_store.put(offline_key, order_data=payload, synced=False, sync_timestamp=0)
                        _close_order_screens()
                        self.notify('Sauvegardé hors ligne', 'warning')

                Clock.schedule_once(_on_response, 0)
            except Exception:
                def _on_network_fail(dt):
                    self.is_sending_order = False
                    self.is_server_reachable = False
                    self.is_offline_mode = True
                    self.offline_store.put(offline_key, order_data=payload, synced=False, sync_timestamp=0)
                    _close_order_screens()
                    self.notify('Sauvegardé hors ligne', 'warning')

                Clock.schedule_once(_on_network_fail, 0)

        threading.Thread(target=_worker, daemon=True).start()

    def process_offline_queue(self, force: bool = False):
        if force:
            self.is_syncing_offline = False
        if self.is_syncing_offline or not self.is_server_reachable or self.sync_paused:
            return
        keys = [
            k for k in self.offline_store.keys()
            if not self.offline_store.get(k).get('synced', False)
            and not self.offline_store.get(k).get('sync_error')
        ]
        if not keys:
            if getattr(self, 'dialog_pending', None) and self.dialog_pending.parent:
                self.refresh_pending_dialog_content()
            self._reset_notification_state(0)
            return

        self.is_syncing_offline = True
        self._sync_next_offline_item(keys)

    def _sync_next_offline_item(self, pending_keys: list = None):
        if pending_keys is None:
            pending_keys = [
                k for k in self.offline_store.keys()
                if not self.offline_store.get(k).get('synced', False)
                and not self.offline_store.get(k).get('sync_error')
            ]

        while pending_keys and not self.offline_store.exists(pending_keys[0]):
            pending_keys.pop(0)

        if not pending_keys:
            self.is_syncing_offline = False
            if getattr(self, 'dialog_pending', None) and self.dialog_pending.parent:
                self.refresh_pending_dialog_content()
                if not [k for k in self.offline_store.keys() if not self.offline_store.get(k).get('synced', False)]:
                    self.dialog_pending.dismiss()
            self._last_tables_sig = None
            if self.sm.current == 'tables':
                self.fetch_tables(manual=False)
            self._reset_notification_state(0)
            return

        key = pending_keys[0]
        remaining_keys = pending_keys[1:]
        try:
            item_entry = self.offline_store.get(key)
            order_data = item_entry['order_data']
        except Exception:
            try:
                if self.offline_store.exists(key):
                    self.offline_store.delete(key)
            except Exception:
                pass
            self._sync_next_offline_item(remaining_keys)
            return

        endpoint = '/api/submit_order'
        if order_data.get('is_simple_payment'):
            endpoint = '/api/submit_payment'
        elif order_data.get('is_expense'):
            endpoint = '/api/add_expense'

        url = f'{self.api_base}{endpoint}'
        headers = ApiClient.build_headers()

        def _worker():
            try:
                resp = requests.post(url, json=order_data, headers=headers, timeout=15, verify=False)
                try:
                    res_data = resp.json()
                except Exception:
                    res_data = {'message': resp.text[:200]}

                def _on_done(dt):
                    if resp.status_code == 200 and isinstance(res_data, dict) and res_data.get('status') == 'success':
                        if key.startswith('offline_'):
                            try:
                                if self.offline_store.exists(key):
                                    self.offline_store.delete(key)
                            except Exception:
                                pass
                        else:
                            item_entry['synced'] = True
                            item_entry['sync_timestamp'] = time.time()
                            item_entry.pop('sync_error', None)
                            self.offline_store.put(key, **item_entry)
                        if getattr(self, 'dialog_pending', None) and self.dialog_pending.parent:
                            self.refresh_pending_dialog_content()
                        self.notify('Synchronisation effectuée ✅', 'success')
                        self._sync_next_offline_item(remaining_keys)
                    elif resp.status_code in (502, 503, 504):
                        self.is_syncing_offline = False
                        self.is_server_reachable = False
                        self.is_offline_mode = True
                        self._reset_notification_state(0)
                        Clock.schedule_once(lambda d: self.process_offline_queue(), 10)
                    else:
                        err_msg = res_data.get('message') if isinstance(res_data, dict) and res_data.get('message') else f'Erreur serveur ({resp.status_code})'
                        item_entry['sync_error'] = ServerProtocol.translate_server_error_fr(str(err_msg))
                        self.offline_store.put(key, **item_entry)
                        self.notify(f"Sync refusée : {item_entry['sync_error']}", 'error')
                        self._sync_next_offline_item(remaining_keys)

                Clock.schedule_once(_on_done, 0)
            except Exception:
                Clock.schedule_once(lambda _dt: [setattr(self, 'is_syncing_offline', False), Clock.schedule_once(lambda d: self.process_offline_queue(), 10)], 0)

        threading.Thread(target=_worker, daemon=True).start()

    def _delete_offline_order(self, key: str):
        try:
            if self.offline_store.exists(key):
                self.offline_store.delete(key)
            self._last_tables_sig = None
            self.refresh_pending_dialog_content()
            if self.cache_store.exists('tables'):
                self.update_tables(None, self.cache_store.get('tables')['data'])
            self.notify('Opération hors ligne supprimée', 'info')
            self._reset_notification_state(0)
        except Exception:
            pass

    def open_pending_orders_dialog(self):
        keys = [k for k in self.offline_store.keys() if not self.offline_store.get(k).get('synced', False)]
        if not keys:
            self.notify('Aucune commande en attente de synchronisation', 'info')
            return
        content = MDBoxLayout(orientation='vertical', spacing=dp(10), size_hint_y=None, height=min(dp(460), Window.height * 0.72), padding=[0, dp(2), 0, 0])
        self.pending_list_container = MDBoxLayout(orientation='vertical', adaptive_height=True, spacing=dp(8), padding=[dp(2), dp(2), dp(2), dp(4)])
        scroll = MDScrollView(size_hint_y=1, bar_width=dp(3))
        scroll.add_widget(self.pending_list_container)
        content.add_widget(scroll)

        btns = MDBoxLayout(orientation='horizontal', spacing=dp(10), size_hint=(1, None), height=dp(46))
        btns.add_widget(self._ui_card_btn('FERMER', (0.92, 0.93, 0.95, 1), text_color=(0.35, 0.35, 0.4, 1), size_hint_x=0.38, height=46, on_release=lambda x: self.dialog_pending.dismiss()))
        btns.add_widget(self._ui_card_btn('SYNCHRONISER', (0.04, 0.62, 0.25, 1), icon='cloud-sync', size_hint_x=0.62, height=46, elevation=1, on_release=lambda x: [self.notify('Synchronisation lancée...', 'info'), self.process_offline_queue(force=True)]))
        content.add_widget(btns)

        self.refresh_pending_dialog_content()
        self.dialog_pending = MDDialog(title='Commandes Hors Ligne', type='custom', content_cls=content, size_hint=(0.94, None), radius=[18, 18, 18, 18], buttons=[])
        self._fit_dialog(self.dialog_pending)
        self.dialog_pending.open()

    def refresh_pending_dialog_content(self):
        if not getattr(self, 'pending_list_container', None):
            return
        self.pending_list_container.clear_widgets()
        keys = [k for k in self.offline_store.keys() if not self.offline_store.get(k).get('synced', False)]
        if not keys:
            self.pending_list_container.add_widget(MDLabel(text='Toutes les opérations ont été synchronisées !', halign='center', theme_text_color='Hint', font_style='Subtitle1', size_hint_y=None, height=dp(80)))
            return

        cached_tables = self.cache_store.get('tables')['data'] if self.cache_store.exists('tables') else []
        table_name_map = {t['id']: t['name'] for t in cached_tables if isinstance(t, dict)}

        for key in keys:
            if not self.offline_store.exists(key):
                continue
            try:
                entry = self.offline_store.get(key)
                data = entry['order_data']
                if data.get('is_expense'):
                    display_text = f"Dépense : {data.get('category', 'Autre')}"
                    total_price = float(data.get('amount', 0) or 0)
                elif data.get('is_simple_payment'):
                    display_text = 'Versement / Règlement'
                    total_price = abs(float(data.get('amount', 0) or 0))
                elif data.get('doc_type') == DOC_BV or data.get('table_id') is None:
                    display_text = 'Vente Rapide (BV)'
                    total_price = sum(float(i['price']) * float(i['qty']) for i in data.get('items', []))
                else:
                    t_name = table_name_map.get(data['table_id'], 'Inconnue')
                    seat_num = data.get('seat_number', 0)
                    display_text = f'Table : {t_name}' if seat_num == 0 else f'Table : {t_name} - Chaise {seat_num}'
                    total_price = sum(float(i['price']) * float(i['qty']) for i in data.get('items', []))

                item_box = MDCard(
                    orientation='horizontal',
                    size_hint_y=None,
                    height=dp(74),
                    padding=[dp(12), dp(8)],
                    spacing=dp(10),
                    radius=[12],
                    elevation=0,
                    md_bg_color=(0.97, 0.98, 0.99, 1),
                    line_color=(0.88, 0.90, 0.94, 1),
                    line_width=1,
                )
                info_layout = MDBoxLayout(orientation='vertical', size_hint_x=1, pos_hint={'center_y': 0.5}, spacing=dp(2))
                info_layout.add_widget(MDLabel(text=self.fix_text(display_text), bold=True, theme_text_color='Primary', font_style='Subtitle2', font_name='ArabicFont', shorten=True))
                info_layout.add_widget(MDLabel(text=FinancialEngine.format_money(total_price), theme_text_color='Secondary', font_style='Caption', bold=True))
                item_box.add_widget(info_layout)
                item_box.add_widget(self._ui_icon_pill('delete-outline', (1, 0.93, 0.93, 1), (0.82, 0.14, 0.14, 1), on_release=lambda x, k=key: self._delete_offline_order(k), size_dp=36, icon_size='19sp'))
                self.pending_list_container.add_widget(item_box)
            except Exception:
                continue

    def update_orientation_layout(self, window, size):
        new_cols = 5 if size[0] > size[1] else 2
        if getattr(self, 'rv_tables', None) and self.rv_tables.children:
            self.rv_tables.children[0].cols = new_cols
        if getattr(self, 'rv_products', None) and self.rv_products.children:
            self.rv_products.children[0].cols = new_cols

    def _build_manage_products_screen(self):
        screen = MDScreen(name='manage_products')
        screen.md_bg_color = (0.95, 0.96, 0.98, 1)
        root_layout = MDBoxLayout(orientation='vertical')
        header_container = MDBoxLayout(orientation='vertical', adaptive_height=True, md_bg_color=(1, 1, 1, 1))

        self.manage_prod_toolbar = self._create_modern_header(
            'Produits & Plats',
            on_back=lambda x: self.go_back(),
            mode_icon='shape-outline',
            on_right=lambda x: self.open_manage_filter_menu(None),
        )
        self.manage_prod_toolbar.subtitle = 'Catalogue & Tarifs'
        header_container.add_widget(self.manage_prod_toolbar)

        search_row = MDBoxLayout(
            orientation='horizontal',
            padding=[dp(12), dp(10), dp(12), dp(6)],
            spacing=dp(8),
            size_hint_y=None,
            height=dp(66),
            md_bg_color=(1, 1, 1, 1),
        )
        search_card = MDCard(
            orientation='horizontal',
            size_hint_x=1,
            size_hint_y=None,
            height=dp(52),
            radius=[12],
            elevation=0,
            md_bg_color=(0.95, 0.96, 0.98, 1),
            line_color=(0.86, 0.88, 0.93, 1),
            line_width=1,
            padding=[dp(12), dp(2), dp(8), dp(2)],
            spacing=dp(8),
            pos_hint={'center_y': 0.5},
        )
        search_card.add_widget(MDIcon(icon='magnify', theme_text_color='Secondary', font_size='20sp', size_hint_x=None, width=dp(22), pos_hint={'center_y': 0.5}))
        self.manage_search_field = SmartTextField(
            hint_text='Rechercher un produit...',
            mode='line',
            active_line=False,
            line_color_normal=(0, 0, 0, 0),
            line_color_focus=(0, 0, 0, 0),
            pos_hint={'center_y': 0.5},
        )
        self.manage_search_field.bind(text=self.filter_manage_products)
        search_card.add_widget(self.manage_search_field)
        self._bind_card_focus(search_card, self.manage_search_field)
        search_row.add_widget(search_card)

        search_row.add_widget(
            self._ui_icon_pill(
                'plus',
                (0.0, 0.65, 0.25, 1),
                (1, 1, 1, 1),
                on_release=lambda x: self.show_manage_product_dialog(None),
                size_dp=50,
                radius=12,
                icon_size='26sp',
            )
        )
        header_container.add_widget(search_row)

        filter_box = MDBoxLayout(orientation='vertical', size_hint_y=None, height=dp(52), padding=[dp(12), 0, dp(12), dp(8)])
        family_card = MDCard(
            size_hint=(1, 1),
            radius=[12],
            md_bg_color=(0.95, 0.96, 0.98, 1),
            line_color=(0.86, 0.88, 0.93, 1),
            line_width=1,
            elevation=0,
            ripple_behavior=True,
            on_release=self.open_manage_filter_menu,
        )
        card_content = MDBoxLayout(orientation='horizontal', padding=[dp(12), 0, dp(10), 0], spacing=dp(8))
        card_content.add_widget(MDIcon(icon='shape-outline', theme_text_color='Primary', font_size='19sp', size_hint_x=None, width=dp(22), pos_hint={'center_y': 0.5}))
        self.btn_manage_family_filter = MDLabel(
            text=FAM_ALL,
            theme_text_color='Custom',
            text_color=(0.15, 0.17, 0.22, 1),
            font_style='Subtitle2',
            bold=True,
            halign='left',
            valign='center',
            font_name='ArabicFont',
        )
        card_content.add_widget(self.btn_manage_family_filter)
        card_content.add_widget(MDIcon(icon='chevron-down', pos_hint={'center_y': 0.5}, theme_text_color='Secondary', size_hint_x=None, width=dp(22)))
        family_card.add_widget(card_content)
        filter_box.add_widget(family_card)
        header_container.add_widget(filter_box)
        header_container.add_widget(MDSeparator(height=dp(1), color=(0.89, 0.91, 0.94, 1)))
        root_layout.add_widget(header_container)

        self.rv_manage_products = ManageProductRV()
        self.rv_manage_products.size_hint_y = 1
        root_layout.add_widget(self.rv_manage_products)
        screen.add_widget(root_layout)
        return screen

    def open_manage_products_screen(self):
        if not self.is_admin_mode:
            return
        self.stop_admin_auto_refresh()
        self.manage_selected_category = FAM_ALL
        if hasattr(self, 'btn_manage_family_filter'):
            self.btn_manage_family_filter.text = FAM_ALL
        if hasattr(self, 'manage_search_field'):
            self.manage_search_field.clear()
        self.sm.transition.direction = 'left'
        self.sm.current = 'manage_products'
        self.load_products()
        self._reapply_manage_product_filters()

    def filter_manage_products(self, instance, text):
        if self._manage_search_timer:
            self._manage_search_timer.cancel()
        self._manage_search_timer = Clock.schedule_once(lambda dt: self._reapply_manage_product_filters(), 0.22)

    def open_manage_filter_menu(self, instance):
        if not self.available_categories:
            self.available_categories = ['Tout']
            self.fetch_categories()
        selectable = [c for c in self.available_categories if c not in ('Tout', FAM_ALL)]
        full_list = [FAM_ALL] + selectable
        cur_fam = getattr(self, 'manage_selected_category', FAM_ALL)
        options = [
            {
                'label': self.fix_text(fam),
                'code': fam,
                'icon': 'shape-outline' if fam == FAM_ALL else 'tag-outline',
                'color': (0.45, 0.48, 0.55, 1),
            }
            for fam in full_list
        ]
        self.filter_dialog = self._ui_filter_menu('Filtrer par famille', options, cur_fam, self.apply_manage_filter)

    def apply_manage_filter(self, category_name: str):
        self.manage_selected_category = category_name
        if hasattr(self, 'btn_manage_family_filter'):
            self.btn_manage_family_filter.text = self.fix_text(category_name)
        self.notify(f'Filtre : {self.fix_text(category_name)}', 'info')
        self._reapply_manage_product_filters()

    def _reapply_manage_product_filters(self, reset_scroll: bool = True):
        if not getattr(self, 'rv_manage_products', None):
            return
        self._manage_filter_seq = getattr(self, '_manage_filter_seq', 0) + 1
        seq = self._manage_filter_seq
        cat = getattr(self, 'manage_selected_category', FAM_ALL)
        query = self.manage_search_field.get_value().lower().strip() if getattr(self, 'manage_search_field', None) else ''
        products_snapshot = list(self.all_products)

        def _filter_worker():
            base = products_snapshot if cat in ('Tout', FAM_ALL) else [p for p in products_snapshot if str(p.get('category', '')) == cat]
            if query:
                if query == 'promo':
                    base = [p for p in base if p.get('has_promo', False)]
                else:
                    tokens = query.split()
                    base = [
                        p for p in base
                        if all(tok in str(p.get('name', '')).lower() for tok in tokens)
                        or query in str(p.get('notes', '')).lower()
                        or query in str(p.get('description', '')).lower()
                    ]
            Clock.schedule_once(lambda dt: self._prepare_manage_products_for_rv(base, reset_scroll=reset_scroll, filter_seq=seq), 0)

        threading.Thread(target=_filter_worker, daemon=True).start()

    @mainthread
    def _prepare_manage_products_for_rv(self, products_list: list, reset_scroll: bool = True, filter_seq: int = None):
        if filter_seq is not None and filter_seq != getattr(self, '_manage_filter_seq', 0):
            return
        if not getattr(self, 'rv_manage_products', None):
            return

        self.manage_products_source = list(products_list)
        if not reset_scroll and self.rv_manage_products.data:
            keep_count = min(len(self.manage_products_source), max(50, getattr(self, 'manage_page_offset', 50)))
            self.manage_page_offset = 0
            self.is_loading_more_manage = True
            batch = self.manage_products_source[:keep_count]
            seq = getattr(self, '_manage_filter_seq', 0)
            threading.Thread(
                target=self._process_manage_batch_worker,
                args=(batch, False, len(batch), seq, True),
                daemon=True,
            ).start()
            return

        self.manage_page_offset = 0
        self.is_loading_more_manage = False
        self.rv_manage_products.loading_lock = False
        self.rv_manage_products.scroll_y = 1.0
        self.rv_manage_products.data = []
        self.load_more_manage_products(reset=True)

    def load_more_manage_products(self, reset: bool = False):
        if getattr(self, 'is_loading_more_manage', False) and not reset:
            return
        if reset:
            self.manage_page_offset = 0
            self.is_loading_more_manage = False
            if self.rv_manage_products:
                self.rv_manage_products.loading_lock = False
                self.rv_manage_products.scroll_y = 1.0
                self.rv_manage_products.data = []

        src = getattr(self, 'manage_products_source', [])
        total_items = len(src)
        if self.manage_page_offset >= total_items:
            self.is_loading_more_manage = False
            if self.rv_manage_products:
                self.rv_manage_products.loading_lock = False
            return
        self.is_loading_more_manage = True
        start = self.manage_page_offset
        end = min(start + 50, total_items)
        batch = src[start:end]
        seq = getattr(self, '_manage_filter_seq', 0)
        threading.Thread(
            target=self._process_manage_batch_worker,
            args=(batch, reset, len(batch), seq, False),
            daemon=True,
        ).start()

    def _process_manage_batch_worker(self, batch: list, reset: bool, batch_len: int, seq: int, replace_in_place: bool):
        today_str = datetime.now().strftime('%Y-%m-%d')
        _, candidate_keys = self.image_cache.build_server_keys(
            self.local_server_ip,
            self.external_server_ip,
            self.active_server_ip,
        )
        rv_data = []
        missing_images = []
        for p in batch:
            p_id = str(p.get('id', ''))
            image_filename = str(p.get('image') or '').strip()
            cached_url = ''
            if image_filename:
                cached_url = self.image_cache.resolve_cached_path(candidate_keys, p_id, image_filename)
                if not cached_url and self.is_server_reachable:
                    missing_images.append((p_id, image_filename))

            unit_val = str(p.get('unit', ''))
            is_exhausted = unit_val in (f'OFF_{today_str}', 'OFF_PERMANENT')
            orig_p = p.get('original_price')
            if orig_p is None or FinancialEngine.to_decimal(orig_p) == 0:
                orig_p = p.get('price', 0)
            price_val = FinancialEngine.to_decimal(p.get('price', 0) if p.get('has_promo') else orig_p)
            s_store = FinancialEngine.to_decimal(p.get('stock_store', p.get('stock', 0)))
            is_unlim = s_store <= UNLIMITED_STOCK_THRESHOLD

            if is_exhausted:
                stock_text = 'Illimité' if is_unlim else f'Qté : {FinancialEngine.format_qty(s_store)}'
                stock_color, stock_bg = [0.65, 0.25, 0.25, 1], [1, 0.93, 0.93, 1]
                icon_name, icon_color, thumb_bg = 'silverware-fork-knife', [0.82, 0.12, 0.12, 1], [1, 0.93, 0.93, 1]
            elif p.get('has_promo'):
                stock_text = 'Promo • Illimité' if is_unlim else f"Promo • Qté : {FinancialEngine.format_qty(s_store)}"
                stock_color, stock_bg = [0.08, 0.42, 0.78, 1], [0.91, 0.95, 1, 1]
                icon_name, icon_color, thumb_bg = 'sale', [0.85, 0.12, 0.12, 1], [1, 0.93, 0.93, 1]
            elif is_unlim:
                stock_text, stock_color, stock_bg = 'Illimité', [0.04, 0.58, 0.22, 1], [0.91, 0.97, 0.92, 1]
                icon_name, icon_color, thumb_bg = 'silverware-fork-knife', [0.09, 0.44, 0.84, 1], [0.93, 0.96, 1, 1]
            else:
                stock_text = f'Qté : {FinancialEngine.format_qty(s_store)}'
                stock_color = [0.08, 0.45, 0.2, 1] if s_store > 0 else [0.82, 0.12, 0.12, 1]
                stock_bg = [0.91, 0.97, 0.92, 1] if s_store > 0 else [1, 0.92, 0.92, 1]
                icon_name, icon_color, thumb_bg = 'silverware-fork-knife', [0.09, 0.44, 0.84, 1], [0.93, 0.96, 1, 1]

            rv_data.append({
                'product_id': p_id,
                'text_name': self.fix_text(p.get('name', '')),
                'text_price': FinancialEngine.format_money(price_val),
                'text_stock': stock_text,
                'icon_name': icon_name,
                'icon_color': icon_color,
                'price_color': [0.0, 0.25, 0.8, 1] if p.get('has_promo') else [0.04, 0.58, 0.22, 1],
                'stock_color': stock_color,
                'stock_bg': stock_bg,
                'thumb_bg': thumb_bg,
                'image_url': cached_url,
                'image_filename': image_filename,
                'is_exhausted': is_exhausted,
                'raw_data': p,
            })

        self._append_manage_batch(rv_data, missing_images, reset, batch_len, seq, replace_in_place)

    @mainthread
    def _append_manage_batch(self, new_data: list, missing_images: list, reset: bool, consumed_len: int, seq: int, replace_in_place: bool):
        if seq != getattr(self, '_manage_filter_seq', 0) or not getattr(self, 'rv_manage_products', None):
            self.is_loading_more_manage = False
            return
        if replace_in_place:
            self.manage_page_offset = consumed_len
            self._replace_rv_data_preserve_scroll(self.rv_manage_products, new_data)
        else:
            self.manage_page_offset = consumed_len if reset else (self.manage_page_offset + consumed_len)
            self._preserve_rv_scroll_on_append(self.rv_manage_products, new_data, reset=reset)
        self.is_loading_more_manage = False

        if missing_images and self.is_server_reachable:
            Clock.schedule_once(
                lambda dt, items=missing_images: [
                    self.ensure_product_image(pid, fn) for pid, fn in items if self.is_server_reachable
                ],
                0.15,
            )

    def toggle_product_availability(self, product: dict):
        if not product:
            return
        if not self.is_server_reachable or self.is_offline_mode:
            self.notify('Modification du statut impossible hors ligne.', 'error')
            return
        if ServerProtocol.is_default_product(product):
            self.notify('Modification interdite (produit système).', 'error')
            return

        pid = str(product.get('id', ''))
        if pid in self._toggling_prod_ids:
            return
        self._toggling_prod_ids.add(pid)

        today_str = datetime.now().strftime('%Y-%m-%d')
        raw_unit = str(product.get('unit', '') or '')
        was_exhausted = raw_unit in (f'OFF_{today_str}', 'OFF_PERMANENT')
        new_unit = '' if was_exhausted else f'OFF_{today_str}'

        orig_p = product.get('original_price')
        if orig_p is None or FinancialEngine.to_decimal(orig_p) == 0:
            orig_p = product.get('price', 0)

        raw_stock_val = FinancialEngine.to_decimal(product.get('stock_store', product.get('stock', 0)))
        if Decimal(str(UNLIMITED_STOCK_THRESHOLD)) < raw_stock_val < Decimal('0'):
            raw_stock_val = Decimal('0')

        payload = {
            'action': 'update',
            'id': product.get('id'),
            'name': product.get('name', ''),
            'barcode': product.get('barcode', ''),
            'description': product.get('description', ''),
            'notes': str(product.get('notes') or ''),
            'product_ref': str(product.get('ref') or product.get('product_ref') or ''),
            'category': product.get('category', '') or '',
            'stock': float(raw_stock_val),
            'cost': float(FinancialEngine.quantize_money(product.get('purchase_price', 0))),
            'price': float(FinancialEngine.quantize_money(orig_p)),
            'price_semi': float(FinancialEngine.quantize_money(product.get('price_semi', 0))),
            'price_wholesale': float(FinancialEngine.quantize_money(product.get('price_wholesale', 0))),
            'image_path': product.get('image', ''),
            'user_name': self.current_user_name,
            'unit': new_unit,
        }

        def _on_ok(req, res):
            self._toggling_prod_ids.discard(pid)
            if isinstance(res, dict) and res.get('status') == 'error':
                self.show_server_error_dialog('Refus du serveur', ServerProtocol.translate_server_error_fr(res.get('message', '')))
                return
            product['unit'] = new_unit
            for p_item in self.all_products:
                if str(p_item.get('id', '')) == pid:
                    p_item['unit'] = new_unit
                    break
            try:
                self.cache_store.put('products', data=self.all_products)
            except Exception:
                pass
            self._reapply_manage_product_filters(reset_scroll=False)
            self.notify('Plat marqué disponible ✅' if was_exhausted else "Plat marqué épuisé pour aujourd'hui", 'success' if was_exhausted else 'warning')

        def _on_fail(req, err):
            self._toggling_prod_ids.discard(pid)
            is_biz, msg = ApiClient.extract_error_message(req, err)
            if is_biz:
                self.show_server_error_dialog('Refus du serveur', msg)
            else:
                self.notify(msg, 'error')

        UrlRequest(
            f'{self.api_base}/api/update_product',
            req_body=json.dumps(payload),
            method='POST',
            on_success=_on_ok,
            on_failure=_on_fail,
            on_error=_on_fail,
            timeout=10,
        )

    def show_zoomed_image(self, image_source: str, title_text: str = 'Image'):
        if not image_source:
            return
        content = MDBoxLayout(
            orientation='vertical',
            padding=[0, dp(4), 0, 0],
            spacing=dp(10),
            size_hint_y=None,
            height=min(dp(420), Window.height * 0.65),
        )
        img_card = MDCard(size_hint=(1, 1), radius=[14], elevation=0, line_color=(0.88, 0.90, 0.94, 1), line_width=1, padding=dp(4))
        img_card.add_widget(FitImage(source=image_source, radius=[12], size_hint=(1, 1), mipmap=True))
        content.add_widget(img_card)
        content.add_widget(self._ui_card_btn('FERMER', (0.92, 0.93, 0.95, 1), text_color=(0.35, 0.35, 0.4, 1), height=46, on_release=lambda x: self.zoom_dialog.dismiss()))
        self.zoom_dialog = MDDialog(title=title_text, type='custom', content_cls=content, size_hint=(0.92, None), radius=[18, 18, 18, 18], buttons=[])
        self._fit_dialog(self.zoom_dialog)
        self.zoom_dialog.open()

    def open_family_selector_dialog(self):
        if not self.available_categories:
            self.available_categories = ['Tout']
            self.fetch_categories()
        selectable = [c for c in self.available_categories if c not in ('Tout', FAM_ALL)]
        if not selectable:
            self.notify('Aucune famille disponible (à créer sur PC).', 'info')
            return
        full_list = ['(Aucune)'] + selectable
        cur_fam = getattr(self, 'current_selected_family_raw', '(Aucune)')
        options = [
            {
                'label': self.fix_text(fam),
                'code': fam,
                'icon': 'shape-outline' if fam == '(Aucune)' else 'tag-outline',
                'color': (0.45, 0.48, 0.55, 1),
            }
            for fam in full_list
        ]
        self.family_dialog = self._ui_filter_menu('Choisir une famille', options, cur_fam, self._select_family)

    def _select_family(self, category_name: str):
        self.current_selected_family_raw = category_name
        if hasattr(self, 'btn_select_family'):
            self.btn_select_family.text = self.fix_text(category_name)
            self.btn_select_family.font_name = 'ArabicFont'

    def show_manage_product_dialog(self, product):
        if not self.is_server_reachable:
            self._ui_info_dialog(
                title='Hors Ligne',
                message='Modification des produits impossible hors ligne.',
                icon='wifi-off',
                markup=False,
            )
            return
        if product and ServerProtocol.is_default_product(product):
            self.notify('Modification interdite (produit système).', 'error')
            return

        is_edit = product is not None
        prod_id_str = str(product.get('id', '')) if is_edit else ''
        val_name = product.get('name', '') if is_edit else ''
        raw_notes = str(product.get('notes') or '').strip() if is_edit else ''
        if raw_notes.lower() in ('none', 'null'):
            raw_notes = ''
        val_reference = raw_notes
        raw_fam = str(product.get('category', '') or '') if is_edit else ''
        val_family = raw_fam if raw_fam and raw_fam.lower() != 'none' else '(Aucune)'
        self.current_selected_family_raw = val_family
        raw_img = str(product.get('image', '') or '').strip() if is_edit else ''
        current_image = '' if raw_img.lower() in ('none', 'null') else raw_img
        raw_unit = str(product.get('unit', '') or '') if is_edit else ''

        def _fmt_price(v):
            d = FinancialEngine.to_decimal(v)
            return f'{d:.2f}' if d > 0 else ''

        val_cost = _fmt_price(product.get('purchase_price', 0)) if is_edit else ''
        if is_edit:
            raw_p1 = product.get('original_price')
            if raw_p1 is None or FinancialEngine.to_decimal(raw_p1) == 0:
                raw_p1 = product.get('price', 0)
            val_p1 = _fmt_price(raw_p1)
        else:
            val_p1 = ''

        raw_stock = FinancialEngine.to_decimal(product.get('stock_store', product.get('stock', 0))) if is_edit else Decimal(str(UNLIMITED_STOCK_VALUE))
        is_unlimited = raw_stock <= UNLIMITED_STOCK_THRESHOLD
        val_stock = '' if is_unlimited else FinancialEngine.format_qty(raw_stock)
        has_movements = bool(product.get('is_used', False)) if is_edit else False

        wrapper = MDBoxLayout(
            orientation='vertical',
            spacing=dp(10),
            size_hint_y=None,
            height=min(dp(560), Window.height * 0.78),
            padding=[0, dp(2), 0, dp(4)],
        )
        scroll = MDScrollView(size_hint_y=1, bar_width=dp(3))
        main_box = MDBoxLayout(orientation='vertical', adaptive_height=True, spacing=dp(10), padding=[0, dp(2), dp(2), dp(8)])

        card_info = self._ui_section_card((1, 1, 1, 1), (0.88, 0.90, 0.94, 1), 'silverware-fork-knife', 'Informations du Plat')

        name_card = MDCard(orientation='horizontal', size_hint=(1, None), height=dp(60), radius=[10], elevation=0, md_bg_color=(0.97, 0.98, 0.99, 1), line_color=(0.86, 0.88, 0.93, 1), line_width=1, padding=[dp(10), dp(4)], spacing=dp(8))
        name_card.add_widget(MDIcon(icon='tag-text-outline', theme_text_color='Secondary', font_size='20sp', size_hint_x=None, width=dp(22), pos_hint={'center_y': 0.5}))
        self.field_name = SmartTextField(text=val_name, hint_text='Désignation (Nom du plat) *', required=True, mode='line', active_line=False, line_color_normal=(0, 0, 0, 0), line_color_focus=(0, 0, 0, 0), pos_hint={'center_y': 0.5})
        name_card.add_widget(self.field_name)
        self._bind_card_focus(name_card, self.field_name)
        card_info.add_widget(name_card)

        ref_card = MDCard(orientation='horizontal', size_hint=(1, None), height=dp(60), radius=[10], elevation=0, md_bg_color=(0.97, 0.98, 0.99, 1), line_color=(0.86, 0.88, 0.93, 1), line_width=1, padding=[dp(10), dp(4)], spacing=dp(8))
        ref_card.add_widget(MDIcon(icon='text', theme_text_color='Secondary', font_size='20sp', size_hint_x=None, width=dp(22), pos_hint={'center_y': 0.5}))
        self.field_reference = SmartTextField(text=val_reference, hint_text='Description / Détails', mode='line', active_line=False, line_color_normal=(0, 0, 0, 0), line_color_focus=(0, 0, 0, 0), pos_hint={'center_y': 0.5})
        ref_card.add_widget(self.field_reference)
        self._bind_card_focus(ref_card, self.field_reference)
        card_info.add_widget(ref_card)

        card_info.add_widget(MDLabel(text='Famille :', font_style='Caption', bold=True, theme_text_color='Secondary', size_hint_y=None, height=dp(16)))
        fam_card = MDCard(
            size_hint=(1, None),
            height=dp(46),
            radius=[12],
            md_bg_color=(0.95, 0.96, 0.98, 1),
            line_color=(0.86, 0.88, 0.93, 1),
            line_width=1,
            elevation=0,
            ripple_behavior=True,
            on_release=lambda x: self.open_family_selector_dialog(),
        )
        fam_inner = MDBoxLayout(orientation='horizontal', padding=[dp(12), 0, dp(10), 0], spacing=dp(8))
        fam_inner.add_widget(MDIcon(icon='shape-outline', theme_text_color='Primary', font_size='19sp', size_hint_x=None, width=dp(22), pos_hint={'center_y': 0.5}))
        self.btn_select_family = MDLabel(
            text=self.fix_text(val_family),
            font_name='ArabicFont',
            theme_text_color='Custom',
            text_color=(0.15, 0.17, 0.22, 1),
            font_style='Subtitle2',
            bold=True,
            halign='left',
            valign='center',
            shorten=True,
            shorten_from='right',
        )
        fam_inner.add_widget(self.btn_select_family)
        fam_inner.add_widget(MDIcon(icon='chevron-down', theme_text_color='Secondary', size_hint_x=None, width=dp(20), pos_hint={'center_y': 0.5}))
        fam_card.add_widget(fam_inner)
        card_info.add_widget(fam_card)

        img_state = {
            'server_image': current_image,
            'local_temp_path': '',
            'deleted': False,
            'zoom_src': '',
            'poll_ev': None,
            'poll_tries': 0,
        }
        dlg_ref = {'dlg': None, 'closed': False}

        def _cleanup_temp_img():
            ev = img_state.get('poll_ev')
            if ev is not None:
                ev.cancel()
                img_state['poll_ev'] = None
            tmp_p = img_state.get('local_temp_path', '')
            if tmp_p and os.path.exists(tmp_p):
                try:
                    os.remove(tmp_p)
                except Exception:
                    pass
            img_state['local_temp_path'] = ''

        box_img = MDCard(
            orientation='horizontal',
            size_hint=(1, None),
            height=dp(68),
            radius=[12],
            elevation=0,
            md_bg_color=(0.96, 0.97, 0.99, 1),
            line_color=(0.86, 0.88, 0.93, 1),
            line_width=1,
            padding=[dp(8), dp(8), dp(8), dp(8)],
            spacing=dp(10),
        )
        thumb_card = MDCard(
            size_hint=(None, None),
            size=(dp(50), dp(50)),
            radius=[10],
            elevation=0,
            md_bg_color=(0.92, 0.94, 0.98, 1),
            line_color=(0.84, 0.87, 0.93, 1),
            line_width=1,
            pos_hint={'center_y': 0.5},
            ripple_behavior=True,
        )
        thumb_fl = MDFloatLayout()
        img_icon = MDIcon(
            icon='image-outline',
            theme_text_color='Custom',
            text_color=(0.45, 0.48, 0.54, 1),
            font_size='24sp',
            size_hint=(None, None),
            size=(dp(28), dp(28)),
            halign='center',
            valign='middle',
            pos_hint={'center_x': 0.5, 'center_y': 0.5},
        )
        img_preview = FitImage(
            source='',
            radius=[9],
            mipmap=True,
            opacity=0,
            pos_hint={'center_x': 0.5, 'center_y': 0.5},
        )
        thumb_fl.add_widget(img_icon)
        thumb_fl.add_widget(img_preview)
        thumb_card.add_widget(thumb_fl)
        box_img.add_widget(thumb_card)

        img_text_col = MDBoxLayout(orientation='vertical', size_hint_x=1, adaptive_height=True, spacing=dp(2), pos_hint={'center_y': 0.5})
        img_text_col.add_widget(MDLabel(text='Image du plat', font_style='Caption', bold=True, theme_text_color='Primary', adaptive_height=True))
        lbl_img_status = MDLabel(text='', font_style='Caption', bold=True, theme_text_color='Custom', text_color=(0.45, 0.48, 0.54, 1), shorten=True, adaptive_height=True)
        img_text_col.add_widget(lbl_img_status)
        box_img.add_widget(img_text_col)

        img_btns_box = MDBoxLayout(orientation='horizontal', adaptive_width=True, spacing=dp(6), pos_hint={'center_y': 0.5})
        box_img.add_widget(img_btns_box)

        def _on_image_picked(new_local_path: str):
            old_tmp = img_state.get('local_temp_path', '')
            if old_tmp and old_tmp != new_local_path and os.path.exists(old_tmp):
                try:
                    os.remove(old_tmp)
                except Exception:
                    pass
            img_state['local_temp_path'] = new_local_path
            img_state['deleted'] = False
            _refresh_img_ui()

        def _on_delete_img_tap(*args):
            old_tmp = img_state.get('local_temp_path', '')
            if old_tmp and os.path.exists(old_tmp):
                try:
                    os.remove(old_tmp)
                except Exception:
                    pass
            img_state['local_temp_path'] = ''
            img_state['deleted'] = True
            _refresh_img_ui()

        def _on_thumb_tap(*args):
            if img_state.get('zoom_src'):
                self.show_zoomed_image(img_state['zoom_src'], self.field_name.get_value().strip() or 'Image du plat')
            else:
                self._pick_product_image_from_device('gallery', _on_image_picked)

        thumb_card.bind(on_release=_on_thumb_tap)

        def _refresh_img_ui():
            has_local = bool(img_state['local_temp_path'] and os.path.exists(img_state['local_temp_path']))
            has_srv = bool(img_state['server_image'] and not img_state['deleted'])
            has_any = has_local or has_srv

            preview_src = ''
            if has_local:
                preview_src = img_state['local_temp_path']
                lbl_img_status.text = 'Nouvelle image prête'
                lbl_img_status.text_color = (0.09, 0.44, 0.84, 1)
                box_img.md_bg_color = (0.93, 0.96, 1, 1)
                box_img.line_color = (0.72, 0.83, 0.96, 1)
            elif has_srv:
                preview_src = self.ensure_product_image(prod_id_str, img_state['server_image'])
                lbl_img_status.text = 'Image actuelle'
                lbl_img_status.text_color = (0.04, 0.58, 0.22, 1)
                box_img.md_bg_color = (0.93, 0.99, 0.95, 1)
                box_img.line_color = (0.72, 0.89, 0.77, 1)
            elif img_state['deleted']:
                lbl_img_status.text = 'Image supprimée (Enregistrer)'
                lbl_img_status.text_color = (0.82, 0.14, 0.14, 1)
                box_img.md_bg_color = (1, 0.95, 0.95, 1)
                box_img.line_color = (0.94, 0.78, 0.78, 1)
            else:
                lbl_img_status.text = 'Aucune image'
                lbl_img_status.text_color = (0.45, 0.48, 0.54, 1)
                box_img.md_bg_color = (0.96, 0.97, 0.99, 1)
                box_img.line_color = (0.86, 0.88, 0.93, 1)

            img_state['zoom_src'] = preview_src
            if preview_src:
                img_preview.source = preview_src
                if getattr(img_preview, '_container', None) is not None and getattr(img_preview._container, 'image', None) is not None:
                    img_preview.reload()
                img_preview.opacity = 1
                img_icon.opacity = 0
            else:
                img_preview.source = ''
                img_preview.opacity = 0
                img_icon.icon = 'image-check' if has_srv else 'image-outline'
                img_icon.text_color = (0.04, 0.58, 0.22, 1) if has_srv else (0.45, 0.48, 0.54, 1)
                img_icon.opacity = 1

            img_btns_box.clear_widgets()
            img_btns_box.add_widget(
                self._ui_icon_pill(
                    'image-edit-outline' if has_any else 'image-plus',
                    (0.88, 0.94, 1, 1),
                    (0.09, 0.44, 0.84, 1),
                    on_release=lambda *a: self._pick_product_image_from_device('gallery', _on_image_picked),
                    size_dp=36,
                    radius=10,
                    icon_size='19sp',
                    border_color=(0.74, 0.85, 0.97, 1),
                )
            )
            if platform == 'android':
                img_btns_box.add_widget(
                    self._ui_icon_pill(
                        'camera-outline',
                        (0.90, 0.98, 0.92, 1),
                        (0.04, 0.58, 0.22, 1),
                        on_release=lambda *a: self._pick_product_image_from_device('camera', _on_image_picked),
                        size_dp=36,
                        radius=10,
                        icon_size='19sp',
                        border_color=(0.70, 0.88, 0.75, 1),
                    )
                )
            if has_any:
                img_btns_box.add_widget(
                    self._ui_icon_pill(
                        'trash-can-outline',
                        (1, 0.92, 0.92, 1),
                        (0.82, 0.14, 0.14, 1),
                        on_release=_on_delete_img_tap,
                        size_dp=36,
                        radius=10,
                        icon_size='19sp',
                        border_color=(0.94, 0.74, 0.74, 1),
                    )
                )

        def _poll_srv_preview(dt):
            if dlg_ref['closed'] or not dlg_ref['dlg'] or not dlg_ref['dlg'].parent:
                img_state['poll_ev'] = None
                return False
            if img_state['local_temp_path'] or img_state['deleted'] or not img_state['server_image']:
                img_state['poll_ev'] = None
                return False
            img_state['poll_tries'] += 1
            cached_src = self.ensure_product_image(prod_id_str, img_state['server_image'])
            if cached_src:
                _refresh_img_ui()
                img_state['poll_ev'] = None
                return False
            if img_state['poll_tries'] >= 15:
                img_state['poll_ev'] = None
                return False
            return True

        _refresh_img_ui()
        if current_image and not img_state['zoom_src']:
            img_state['poll_ev'] = Clock.schedule_interval(_poll_srv_preview, 0.4)

        card_info.add_widget(box_img)
        main_box.add_widget(card_info)

        self.chk_unlimited = None
        self.field_stock = None
        self.field_cost = None
        if not has_movements:
            card_stock = self._ui_section_card((0.96, 0.98, 1, 1), (0.82, 0.89, 0.97, 1), 'package-variant', 'Disponibilité / Stock', icon_color=(0.09, 0.44, 0.84, 1))
            row_stock = MDBoxLayout(orientation='horizontal', spacing=dp(10), adaptive_height=True)
            unlim_card = MDCard(
                orientation='horizontal',
                size_hint_x=0.46,
                size_hint_y=None,
                height=dp(56),
                radius=[10],
                elevation=0,
                md_bg_color=(1, 1, 1, 1),
                line_color=(0.84, 0.89, 0.96, 1),
                line_width=1,
                padding=[dp(4), 0, dp(8), 0],
                spacing=dp(2),
                pos_hint={'center_y': 0.5},
                ripple_behavior=True,
            )
            self.chk_unlimited = MDCheckbox(active=is_unlimited, size_hint=(None, None), size=(dp(38), dp(38)), pos_hint={'center_y': 0.5})
            unlim_card.bind(on_release=lambda *a: setattr(self.chk_unlimited, 'active', not self.chk_unlimited.active))
            unlim_card.add_widget(self.chk_unlimited)
            unlim_card.add_widget(MDLabel(text='Illimité', font_style='Subtitle2', bold=True, theme_text_color='Primary', valign='middle', pos_hint={'center_y': 0.5}))

            stock_input_card = MDCard(orientation='horizontal', size_hint_x=0.54, size_hint_y=None, height=dp(56), radius=[10], elevation=0, md_bg_color=(1, 1, 1, 1), line_color=(0.84, 0.89, 0.96, 1), line_width=1, padding=[dp(10), dp(4)])
            self.field_stock = MDTextField(text=val_stock, hint_text='Quantité', input_filter='float', mode='line', active_line=False, line_color_normal=(0, 0, 0, 0), line_color_focus=(0, 0, 0, 0), pos_hint={'center_y': 0.5})
            stock_input_card.add_widget(self.field_stock)
            self._bind_card_focus(stock_input_card, self.field_stock)

            self.chk_unlimited.bind(active=lambda chk, val: setattr(self.field_stock, 'disabled', bool(val)))
            self.field_stock.disabled = is_unlimited
            row_stock.add_widget(unlim_card)
            row_stock.add_widget(stock_input_card)
            card_stock.add_widget(row_stock)
            main_box.add_widget(card_stock)

            card_cost = self._ui_section_card((1, 0.96, 0.96, 1), (0.94, 0.80, 0.80, 1), 'cash-minus', "Prix d'Achat / Coût", icon_color=(0.82, 0.16, 0.16, 1))
            cost_input_card = MDCard(orientation='horizontal', size_hint=(1, None), height=dp(58), radius=[10], elevation=0, md_bg_color=(1, 1, 1, 1), line_color=(0.94, 0.82, 0.82, 1), line_width=1, padding=[dp(12), dp(4)])
            self.field_cost = MDTextField(text=val_cost, hint_text="Prix d'achat / Coût (DA)", input_filter='float', mode='line', active_line=False, line_color_normal=(0, 0, 0, 0), line_color_focus=(0, 0, 0, 0), text_color_normal=(0.82, 0.1, 0.1, 1), text_color_focus=(0.82, 0.1, 0.1, 1), pos_hint={'center_y': 0.5})
            cost_input_card.add_widget(self.field_cost)
            self._bind_card_focus(cost_input_card, self.field_cost)
            card_cost.add_widget(cost_input_card)
            main_box.add_widget(card_cost)

        card_selling = self._ui_section_card((0.95, 0.99, 0.96, 1), (0.74, 0.89, 0.79, 1), 'cash-plus', 'Prix de Vente (Détail)', icon_color=(0.04, 0.58, 0.22, 1))
        p1_input_card = MDCard(orientation='horizontal', size_hint=(1, None), height=dp(58), radius=[10], elevation=0, md_bg_color=(1, 1, 1, 1), line_color=(0.74, 0.89, 0.79, 1), line_width=1, padding=[dp(12), dp(4)])
        self.field_p1 = MDTextField(text=val_p1, hint_text='Prix Détail (DA) *', input_filter='float', mode='line', active_line=False, line_color_normal=(0, 0, 0, 0), line_color_focus=(0, 0, 0, 0), text_color_normal=(0, 0.52, 0.15, 1), text_color_focus=(0, 0.65, 0.2, 1), pos_hint={'center_y': 0.5})
        p1_input_card.add_widget(self.field_p1)
        self._bind_card_focus(p1_input_card, self.field_p1)
        card_selling.add_widget(p1_input_card)
        main_box.add_widget(card_selling)

        scroll.add_widget(main_box)
        wrapper.add_widget(scroll)

        btn_save_ref = {'btn': None}
        self._saving_product_in_progress = False

        def _close_dialog(*_):
            _cleanup_temp_img()
            self._saving_product_in_progress = False
            if dlg_ref['dlg'] is not None:
                dlg_ref['dlg'].dismiss()

        def _set_save_busy(busy: bool):
            self._saving_product_in_progress = busy
            if btn_save_ref['btn'] is not None:
                btn_save_ref['btn'].disabled = busy
                btn_save_ref['btn'].opacity = 0.65 if busy else 1.0

        def _save_product(x):
            if getattr(self, '_saving_product_in_progress', False):
                return
            name_val = self.field_name.get_value().strip()
            if not name_val:
                self.field_name.error = True
                self.notify('La désignation est obligatoire.', 'error')
                return

            def _dec_field(tf) -> Decimal:
                if not tf or not tf.text:
                    return Decimal('0')
                return FinancialEngine.to_decimal(tf.text)

            p1 = _dec_field(self.field_p1)
            if has_movements:
                stock_val = raw_stock
                cost_val = FinancialEngine.to_decimal(product.get('purchase_price', 0))
            else:
                stock_val = Decimal(str(UNLIMITED_STOCK_VALUE)) if (self.chk_unlimited and self.chk_unlimited.active) else _dec_field(self.field_stock)
                cost_val = _dec_field(self.field_cost)

            if any(v < 0 or v >= MAX_AMOUNT_LIMIT for v in (p1, cost_val)):
                self.show_server_error_dialog('Montant invalide', 'Les prix doivent être positifs et inférieurs aux limites autorisées.')
                return
            if not has_movements:
                if stock_val > UNLIMITED_STOCK_THRESHOLD and (stock_val < 0 or stock_val > MAX_QTY_LIMIT):
                    self.show_server_error_dialog('Quantité invalide', 'La quantité en stock est hors limites autorisées.')
                    return
                if stock_val > 0 and (stock_val * cost_val) >= MAX_AMOUNT_LIMIT:
                    self.show_server_error_dialog('Valeur stock invalide', 'La valeur initiale du stock dépasse la limite autorisée.')
                    return

            fam_val = getattr(self, 'current_selected_family_raw', '')
            if fam_val in ('(Aucune)', 'Tout', FAM_ALL):
                fam_val = ''

            details_val = self.field_reference.get_value().strip()
            _set_save_busy(True)

            def _submit_product_payload(final_image_path: str):
                payload = {
                    'action': 'update' if is_edit else 'add',
                    'id': product['id'] if is_edit else None,
                    'name': name_val,
                    'barcode': product.get('barcode', '') if is_edit else '',
                    'description': product.get('description', '') if is_edit else '',
                    'notes': details_val,
                    'product_ref': str(product.get('ref') or product.get('product_ref') or '') if is_edit else '',
                    'category': fam_val,
                    'stock': float(stock_val),
                    'cost': float(FinancialEngine.quantize_money(cost_val)),
                    'price': float(FinancialEngine.quantize_money(p1)),
                    'price_semi': float(FinancialEngine.quantize_money(product.get('price_semi', 0))) if is_edit else 0.0,
                    'price_wholesale': float(FinancialEngine.quantize_money(product.get('price_wholesale', 0))) if is_edit else 0.0,
                    'image_path': final_image_path,
                    'user_name': self.current_user_name,
                    'unit': raw_unit if is_edit else '',
                }
                endpoint = '/api/update_product' if is_edit else '/api/add_product'

                def _on_ok(req, res):
                    _set_save_busy(False)
                    if isinstance(res, dict) and res.get('status') == 'error':
                        self.show_server_error_dialog('Refus du serveur', ServerProtocol.translate_server_error_fr(res.get('message', '')))
                        return
                    if is_edit:
                        new_p1 = float(FinancialEngine.quantize_money(p1))
                        product['name'] = name_val
                        product['notes'] = details_val
                        product['category'] = fam_val
                        product['image'] = final_image_path
                        product['original_price'] = new_p1
                        if not product.get('has_promo'):
                            product['price'] = new_p1
                        if not has_movements:
                            product['stock'] = float(stock_val)
                            product['stock_store'] = float(stock_val)
                            product['purchase_price'] = float(FinancialEngine.quantize_money(cost_val))
                        for p_item in self.all_products:
                            if str(p_item.get('id', '')) == prod_id_str:
                                p_item.update(product)
                                break
                        if not final_image_path and getattr(self, 'image_cache', None):
                            primary_key, _ = self.image_cache.build_server_keys(
                                self.local_server_ip,
                                self.external_server_ip,
                                self.active_server_ip,
                            )
                            self.image_cache.clean_old_versions(primary_key, prod_id_str, '')
                            self.image_cache.clear_memory_cache()
                        try:
                            self.cache_store.put('products', data=self.all_products)
                        except Exception:
                            pass
                        self._reapply_manage_product_filters(reset_scroll=False)
                        self._reapply_current_product_filters(reset_scroll=False)
                    elif isinstance(res, dict) and res.get('id') and final_image_path and img_state['local_temp_path'] and os.path.exists(img_state['local_temp_path']) and getattr(self, 'image_cache', None):
                        try:
                            import shutil
                            new_pid = str(res['id'])
                            primary_key, _ = self.image_cache.build_server_keys(
                                self.local_server_ip,
                                self.external_server_ip,
                                self.active_server_ip,
                            )
                            cached_target = self.image_cache.get_cache_path(primary_key, new_pid, urllib.parse.quote(final_image_path))
                            if cached_target:
                                tmp_cache = f'{cached_target}.tmp'
                                shutil.copyfile(img_state['local_temp_path'], tmp_cache)
                                os.replace(tmp_cache, cached_target)
                                self.image_cache.register_cached_path(primary_key, new_pid, final_image_path, cached_target)
                        except Exception:
                            pass
                    _cleanup_temp_img()
                    if not dlg_ref['closed'] and dlg_ref['dlg'] is not None:
                        dlg_ref['dlg'].dismiss()
                    self.load_products()
                    self.notify('Produit enregistré avec succès', 'success')

                def _on_fail(req, err):
                    _set_save_busy(False)
                    is_biz, msg = ApiClient.extract_error_message(req, err)
                    if is_biz:
                        self.show_server_error_dialog('Refus du serveur', msg)
                    else:
                        self.notify(msg, 'error')

                UrlRequest(
                    f'{self.api_base}{endpoint}',
                    req_body=json.dumps(payload),
                    method='POST',
                    on_success=_on_ok,
                    on_failure=_on_fail,
                    on_error=_on_fail,
                    timeout=10,
                )

            if img_state['local_temp_path'] and os.path.exists(img_state['local_temp_path']):
                new_img_filename = f'prod_{int(time.time())}_{random.randint(1000, 9999)}.jpg'
                self.notify("Envoi de l'image...", 'info')

                def _on_img_uploaded(ok: bool, uploaded_name: str, err_msg: str):
                    if not ok:
                        _set_save_busy(False)
                        self.show_server_error_dialog("Erreur d'envoi image", err_msg or "Impossible d'envoyer l'image.")
                        return
                    _submit_product_payload(uploaded_name)

                self._upload_product_image_to_server(
                    img_state['local_temp_path'],
                    new_img_filename,
                    _on_img_uploaded,
                    product_id=prod_id_str,
                )
            else:
                final_img = '' if img_state['deleted'] else img_state['server_image']
                _submit_product_payload(final_img)

        def _delete_product(x):
            if not is_edit:
                return
            if has_movements:
                self.show_server_error_dialog(
                    'Suppression interdite',
                    "Ce produit a déjà été utilisé dans des commandes.\nIl est impossible de le supprimer pour préserver l'historique.",
                )
                return

            def _confirm_del():
                def _on_del_ok(r, s):
                    if isinstance(s, dict) and s.get('status') == 'error':
                        self.show_server_error_dialog('Suppression refusée', ServerProtocol.translate_server_error_fr(s.get('message', '')))
                        return
                    _cleanup_temp_img()
                    if not dlg_ref['closed'] and dlg_ref['dlg'] is not None:
                        dlg_ref['dlg'].dismiss()
                    self.all_products = [p for p in self.all_products if str(p.get('id', '')) != prod_id_str]
                    try:
                        self.cache_store.put('products', data=self.all_products)
                    except Exception:
                        pass
                    self._reapply_manage_product_filters(reset_scroll=False)
                    self.load_products()
                    self.notify('Produit supprimé', 'success')

                def _on_del_fail(r, e):
                    _, msg = ApiClient.extract_error_message(r, e)
                    self.show_server_error_dialog('Suppression refusée', msg)

                UrlRequest(
                    f'{self.api_base}/api/delete_product',
                    req_body=json.dumps({'id': product['id']}),
                    method='POST',
                    on_success=_on_del_ok,
                    on_failure=_on_del_fail,
                    on_error=_on_del_fail,
                    timeout=10,
                )

            self.del_confirm_dialog = self._ui_confirm_dialog(
                title='Confirmation de suppression',
                message='Voulez-vous vraiment supprimer ce produit ?',
                confirm_text='OUI, SUPPRIMER',
                cancel_text='NON',
                icon='trash-can-outline',
                confirm_icon='trash-can-outline',
                on_confirm=_confirm_del,
            )

        btns = MDBoxLayout(orientation='horizontal', spacing=dp(8), size_hint=(1, None), height=dp(50), padding=[0, dp(2), 0, 0])
        btns.add_widget(
            self._ui_card_btn(
                'FERMER',
                (0.92, 0.93, 0.95, 1),
                text_color=(0.35, 0.35, 0.4, 1),
                size_hint_x=0.30 if is_edit else 0.35,
                height=48,
                on_release=_close_dialog,
            )
        )
        if is_edit:
            btns.add_widget(
                self._ui_icon_pill(
                    'trash-can-outline',
                    (1, 0.92, 0.92, 1),
                    (0.82, 0.12, 0.12, 1),
                    on_release=_delete_product,
                    border_color=(0.94, 0.74, 0.74, 1),
                    size_dp=48,
                    radius=12,
                )
            )
        btn_save = self._ui_card_btn(
            'ENREGISTRER',
            (0.0, 0.62, 0.25, 1),
            icon='check-circle-outline',
            size_hint_x=0.70 if is_edit else 0.65,
            height=48,
            elevation=1,
            on_release=_save_product,
        )
        btn_save_ref['btn'] = btn_save
        btns.add_widget(btn_save)
        wrapper.add_widget(btns)

        def _on_dialog_dismiss(*_):
            dlg_ref['closed'] = True
            _cleanup_temp_img()
            self._saving_product_in_progress = False
            if getattr(self, 'dialog', None) is dlg_ref['dlg']:
                self.dialog = None

        dlg = MDDialog(
            title='Fiche Produit' if is_edit else 'Nouveau Produit / Plat',
            type='custom',
            content_cls=wrapper,
            buttons=[],
            size_hint=(0.96, None),
            radius=[18, 18, 18, 18],
        )
        dlg_ref['dlg'] = dlg
        self.dialog = dlg
        dlg.bind(on_dismiss=_on_dialog_dismiss)
        self._fit_dialog(dlg, top_pad=14, side_pad=14, bottom_pad=14)
        dlg.open()
        if not is_edit:
            Clock.schedule_once(lambda x: setattr(self.field_name, 'focus', True), 0.35)

    def open_add_expense_dialog(self, edit_data=None):
        if getattr(self, 'expense_dialog', None):
            try:
                self.expense_dialog.dismiss()
            except Exception:
                pass
        Window.release_all_keyboards()

        self.editing_expense_id = edit_data['id'] if edit_data else None
        is_edit = edit_data is not None
        init_cat = edit_data['category'] if is_edit else 'Autre'
        self._exp_raw_category = init_cat
        cat_st = get_expense_style(init_cat)
        init_amt = FinancialEngine.format_qty(edit_data['amount']) if is_edit else '0.00'
        self._exp_reset_mode = True

        target_h = min(dp(600), Window.height * 0.90)
        content = MDBoxLayout(
            orientation='vertical',
            spacing=dp(8),
            size_hint_y=None,
            height=target_h,
            padding=[0, 0, 0, dp(2)],
        )

        content.add_widget(
            MDLabel(
                text='Modifier la dépense' if is_edit else 'Nouvelle Dépense',
                font_style='H6',
                bold=True,
                theme_text_color='Primary',
                halign='center',
                valign='center',
                size_hint_y=None,
                height=dp(28),
            )
        )

        amt_card = MDCard(
            orientation='vertical',
            size_hint=(1, None),
            height=dp(74),
            radius=[14],
            elevation=0,
            md_bg_color=(1, 0.96, 0.96, 1),
            line_color=(0.85, 0.18, 0.18, 1),
            line_width=1.4,
            padding=[dp(12), dp(6)],
            spacing=dp(2),
        )
        amt_card.add_widget(
            MDLabel(
                text='MONTANT DE LA DÉPENSE (DA)',
                font_style='Caption',
                bold=True,
                halign='center',
                theme_text_color='Custom',
                text_color=(0.78, 0.14, 0.14, 1),
                size_hint_y=None,
                height=dp(16),
            )
        )
        amt_row = MDFloatLayout(size_hint_y=1)
        self.expense_amount_field = MDLabel(
            text=init_amt,
            font_size='30sp',
            bold=True,
            halign='center',
            valign='middle',
            theme_text_color='Custom',
            text_color=(0.1, 0.12, 0.16, 1) if is_edit else (0.55, 0.58, 0.64, 1),
            pos_hint={'center_x': 0.5, 'center_y': 0.5},
        )

        def _clear_exp_amount(*_):
            self._exp_reset_mode = True
            self.expense_amount_field.text = '0.00'
            self.expense_amount_field.text_color = (0.55, 0.58, 0.64, 1)

        amt_row.add_widget(self.expense_amount_field)
        amt_row.add_widget(
            MDIconButton(
                icon='close-circle-outline',
                theme_text_color='Custom',
                text_color=(0.62, 0.42, 0.42, 1),
                icon_size='20sp',
                pos_hint={'right': 1.0, 'center_y': 0.5},
                on_release=_clear_exp_amount,
            )
        )
        amt_card.add_widget(amt_row)
        content.add_widget(amt_card)

        cat_icon = MDIcon(
            icon=cat_st['icon'],
            theme_text_color='Custom',
            text_color=cat_st['color'],
            font_size='20sp',
            size_hint=(None, None),
            size=(dp(22), dp(22)),
            pos_hint={'center_y': 0.5},
        )
        self.expense_cat_field = MDLabel(
            text=self.fix_text(init_cat),
            font_name='ArabicFont',
            font_style='Subtitle2',
            bold=True,
            theme_text_color='Primary',
            halign='left',
            valign='middle',
            shorten=True,
            shorten_from='right',
            pos_hint={'center_y': 0.5},
        )

        def _set_exp_cat(val: str):
            st = get_expense_style(val)
            self._exp_raw_category = val
            self.expense_cat_field.text = self.fix_text(val)
            cat_icon.icon = st['icon']
            cat_icon.text_color = st['color']
            cat_card.md_bg_color = st['bg']
            cat_card.line_color = (st['color'][0], st['color'][1], st['color'][2], 0.35)

        def _open_cat_picker(*args):
            if hasattr(self, 'expense_desc_field'):
                self.expense_desc_field.focus = False
            Window.release_all_keyboards()
            if getattr(self, 'exp_cat_dialog', None):
                try:
                    self.exp_cat_dialog.dismiss()
                except Exception:
                    pass
            options = [
                {
                    'label': self.fix_text(c),
                    'code': c,
                    'icon': get_expense_style(c)['icon'],
                    'color': get_expense_style(c)['color'],
                }
                for c in EXPENSE_CATEGORIES
            ]
            self.exp_cat_dialog = self._ui_filter_menu('Catégorie de dépense', options, getattr(self, '_exp_raw_category', init_cat), _set_exp_cat)

        cat_card = MDCard(
            orientation='horizontal',
            size_hint=(1, None),
            height=dp(46),
            radius=[12],
            elevation=0,
            md_bg_color=cat_st['bg'],
            line_color=(cat_st['color'][0], cat_st['color'][1], cat_st['color'][2], 0.35),
            line_width=1,
            padding=[dp(12), 0, dp(10), 0],
            spacing=dp(10),
            ripple_behavior=True,
            on_release=_open_cat_picker,
        )
        cat_card.add_widget(cat_icon)
        cat_card.add_widget(self.expense_cat_field)
        cat_card.add_widget(MDIcon(icon='chevron-down', theme_text_color='Secondary', font_size='21sp', size_hint_x=None, width=dp(22), pos_hint={'center_y': 0.5}))
        content.add_widget(cat_card)

        desc_card = MDCard(
            orientation='horizontal',
            size_hint=(1, None),
            height=dp(58),
            radius=[12],
            elevation=0,
            md_bg_color=(0.96, 0.97, 0.99, 1),
            line_color=(0.86, 0.88, 0.93, 1),
            line_width=1,
            padding=[dp(12), dp(4), dp(10), dp(4)],
            spacing=dp(8),
        )
        desc_card.add_widget(MDIcon(icon='note-text-outline', theme_text_color='Secondary', font_size='20sp', size_hint=(None, None), size=(dp(22), dp(22)), pos_hint={'center_y': 0.5}))
        self.expense_desc_field = SmartTextField(
            hint_text='Détails / Note (optionnel)',
            text=edit_data['description'] if is_edit else '',
            mode='line',
            active_line=False,
            line_color_normal=(0, 0, 0, 0),
            line_color_focus=(0, 0, 0, 0),
            pos_hint={'center_y': 0.5},
        )
        if is_edit:
            self.expense_desc_field.set_raw_value(edit_data['description'])
        desc_card.add_widget(self.expense_desc_field)
        self._bind_card_focus(desc_card, self.expense_desc_field)
        content.add_widget(desc_card)

        def _digit(d: str):
            if getattr(self, 'expense_desc_field', None) and self.expense_desc_field.focus:
                self.expense_desc_field.focus = False
                Window.release_all_keyboards()
            cur = self.expense_amount_field.text
            if self._exp_reset_mode:
                self.expense_amount_field.text = '0.' if d == '.' else d
                self._exp_reset_mode = False
            elif d == '.':
                if '.' not in cur and len(cur) < 12:
                    self.expense_amount_field.text = '0.' if not cur else cur + '.'
            elif cur in ('0', '0.00'):
                self.expense_amount_field.text = d
            elif len(cur) < 12:
                self.expense_amount_field.text = cur + d
            self.expense_amount_field.text_color = (0.1, 0.12, 0.16, 1)

        def _bkspc(*_):
            if getattr(self, 'expense_desc_field', None) and self.expense_desc_field.focus:
                self.expense_desc_field.focus = False
                Window.release_all_keyboards()
            cur = self.expense_amount_field.text
            if self._exp_reset_mode and cur == '0.00':
                return
            self._exp_reset_mode = False
            new_val = cur[:-1] if cur else ''
            if not new_val:
                self.expense_amount_field.text = '0.00'
                self.expense_amount_field.text_color = (0.55, 0.58, 0.64, 1)
                self._exp_reset_mode = True
            else:
                self.expense_amount_field.text = new_val
                self.expense_amount_field.text_color = (0.1, 0.12, 0.16, 1)

        grid = MDGridLayout(cols=3, spacing=dp(7), size_hint_y=1)
        for key in ('7', '8', '9', '4', '5', '6', '1', '2', '3', '.', '0', 'DEL'):
            if key == 'DEL':
                del_card = MDCard(md_bg_color=(1, 0.93, 0.93, 1), line_color=(0.94, 0.78, 0.78, 1), line_width=1, radius=[12], elevation=0, ripple_behavior=True, on_release=_bkspc)
                d_fl = MDFloatLayout()
                d_fl.add_widget(MDIcon(icon='backspace-outline', theme_text_color='Custom', text_color=(0.82, 0.14, 0.14, 1), font_size='22sp', size_hint=(None, None), size=(dp(24), dp(24)), halign='center', valign='middle', pos_hint={'center_x': 0.5, 'center_y': 0.5}))
                del_card.add_widget(d_fl)
                grid.add_widget(del_card)
            else:
                key_card = MDCard(md_bg_color=(0.96, 0.97, 0.99, 1), line_color=(0.88, 0.90, 0.94, 1), line_width=1, radius=[12], elevation=0, ripple_behavior=True, on_release=lambda x, k=key: _digit(k))
                key_card.add_widget(MDLabel(text=key, halign='center', valign='middle', font_size='21sp', bold=True, theme_text_color='Custom', text_color=(0.12, 0.14, 0.18, 1)))
                grid.add_widget(key_card)
        content.add_widget(grid)

        if not is_edit:
            content.add_widget(
                self._ui_card_btn(
                    "VOIR L'HISTORIQUE",
                    (0.09, 0.44, 0.84, 1),
                    text_color=(1, 1, 1, 1),
                    icon='history',
                    height=42,
                    radius=12,
                    size_hint_x=1,
                    font_size='13.5sp',
                    elevation=2,
                    on_release=lambda x: [
                        Window.release_all_keyboards(),
                        self.expense_dialog.dismiss(),
                        self.open_expense_history_dialog(),
                    ],
                )
            )

        def _on_save_tap(*args):
            if hasattr(self, 'expense_desc_field'):
                self.expense_desc_field.focus = False
            Window.release_all_keyboards()
            self.submit_expense(None)

        self.btn_submit_exp = self._ui_card_btn(
            'MODIFIER' if is_edit else 'ENREGISTRER',
            (0.09, 0.44, 0.84, 1) if is_edit else (0.0, 0.62, 0.25, 1),
            icon='check-circle-outline',
            size_hint_x=0.64,
            height=48,
            font_size='14sp',
            elevation=1,
            on_release=_on_save_tap,
        )

        btns = MDBoxLayout(orientation='horizontal', spacing=dp(10), size_hint=(1, None), height=dp(48))
        btns.add_widget(
            self._ui_card_btn(
                'ANNULER',
                (0.92, 0.93, 0.95, 1),
                text_color=(0.35, 0.35, 0.4, 1),
                size_hint_x=0.38,
                height=48,
                font_size='13sp',
                on_release=lambda x: [Window.release_all_keyboards(), self.expense_dialog.dismiss()],
            )
        )
        btns.add_widget(self.btn_submit_exp)
        content.add_widget(btns)

        self.expense_dialog = MDDialog(
            title='',
            type='custom',
            content_cls=content,
            size_hint=(0.94, None),
            radius=[20, 20, 20, 20],
            buttons=[],
        )
        self._fit_dialog(self.expense_dialog, top_pad=14, side_pad=14, bottom_pad=12, spacer_top=0)
        self.expense_dialog.open()

    def submit_expense(self, instance):
        now = time.time()
        if now - getattr(self, '_last_exp_click_time', 0) < 1.2:
            return
        self._last_exp_click_time = now

        amt_dec = FinancialEngine.to_decimal(self.expense_amount_field.text.strip())
        if amt_dec <= 0 or amt_dec >= MAX_AMOUNT_LIMIT:
            self.notify('Montant invalide ou hors limites.', 'error')
            return
        cat = str(getattr(self, '_exp_raw_category', '') or '').strip() or 'Autre'
        desc = self.expense_desc_field.get_value().strip() or '-'
        is_edit = bool(getattr(self, 'editing_expense_id', None))

        if is_edit:
            payload = {'id': self.editing_expense_id, 'amount': float(FinancialEngine.quantize_money(amt_dec)), 'category': cat, 'description': desc}
            url = f'{self.api_base}/api/update_expense'
        else:
            payload = {
                'amount': float(FinancialEngine.quantize_money(amt_dec)),
                'category': cat,
                'description': desc,
                'user_name': self.current_user_name,
                'timestamp': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
            }
            url = f'{self.api_base}/api/add_expense'

        if not self.is_server_reachable:
            if is_edit:
                self.notify('Modification impossible hors ligne.', 'error')
            else:
                self.save_expense_offline(payload)
                if getattr(self, 'expense_dialog', None):
                    self.expense_dialog.dismiss()
            return

        self.btn_submit_exp.disabled = True
        self.notify('Envoi en cours...', 'info')

        def _on_ok(req, res):
            self.btn_submit_exp.disabled = False
            if isinstance(res, dict) and res.get('status') == 'success':
                self.notify('Opération réussie ✅', 'success')
                self.fetch_admin_stats(show_notification=False)
                if getattr(self, 'expense_dialog', None):
                    self.expense_dialog.dismiss()
                if is_edit:
                    self.open_expense_history_dialog()
            else:
                msg = ServerProtocol.translate_server_error_fr(res.get('message', '') if isinstance(res, dict) else '')
                self.show_server_error_dialog('Refus du serveur', msg)

        def _on_fail(req, err):
            self.btn_submit_exp.disabled = False
            is_biz, msg = ApiClient.extract_error_message(req, err)
            if is_biz:
                self.show_server_error_dialog('Refus du serveur', msg)
            elif is_edit:
                self.notify('Modification impossible hors ligne.', 'error')
            else:
                self.save_expense_offline(payload)
                if getattr(self, 'expense_dialog', None):
                    self.expense_dialog.dismiss()

        UrlRequest(url, req_body=json.dumps(payload), method='POST', on_success=_on_ok, on_failure=_on_fail, on_error=_on_fail, timeout=8)

    def save_expense_offline(self, payload: dict):
        payload['is_expense'] = True
        key_name = f'{int(time.time())}_{random.randint(1000, 9999)}_EXP'
        self.offline_store.put(key_name, order_data=payload, synced=False, sync_timestamp=0)
        self.notify('Hors ligne : dépense sauvegardée localement.', 'warning')
        self._reset_notification_state(0)

    def open_expense_date_picker(self, instance):
        dp_dlg = MDDatePicker(mode='range')
        dp_dlg.bind(on_save=lambda inst, val, dr: self.filter_expenses_list('custom', dr[0], dr[-1]) if dr else self.filter_expenses_list('custom', val, val))
        dp_dlg.open()

    def filter_expenses_list(self, ftype: str = 'auj', start_d=None, end_d=None):
        today = datetime.now().date()
        cal_lbl = 'CAL'
        active_k = ftype
        if ftype == 'custom' and start_d:
            s_d, e_d = start_d, (end_d or start_d)
            cal_lbl = s_d.strftime('%d/%m') if s_d == e_d else 'CAL'
        elif ftype == 'hier':
            s_d = e_d = today - timedelta(days=1)
        elif ftype == 'semaine':
            s_d = today - timedelta(days=(today.weekday() + 2) % 7)
            e_d = today
        elif ftype == 'mois':
            s_d = today.replace(day=1)
            e_d = today
        elif ftype == 'tout':
            s_d = datetime.strptime('2000-01-01', '%Y-%m-%d').date()
            e_d = today
        else:
            active_k = 'auj'
            s_d = e_d = today

        if getattr(self, 'exp_period_btns', None):
            self._activate_period_tab(self.exp_period_btns, active_k, cal_lbl)

        self.expense_start_date = str(s_d)
        self.expense_end_date = str(e_d)
        if getattr(self, 'lbl_exp_period', None):
            if active_k == 'tout':
                self.lbl_exp_period.text = 'Période : Tout le temps'
            else:
                self.lbl_exp_period.text = f"Date : {s_d.strftime('%d/%m/%Y')}" if s_d == e_d else f"Du {s_d.strftime('%d/%m/%Y')} au {e_d.strftime('%d/%m/%Y')}"
        self.fetch_expenses_list()

    def open_expense_filter_menu(self, instance):
        cur_cat = getattr(self, 'current_exp_category', FAM_ALL)
        options = [{'label': 'Tout', 'code': FAM_ALL, 'icon': 'filter-check', 'color': (0.1, 0.45, 0.85, 1)}]
        for c in EXPENSE_CATEGORIES:
            st = get_expense_style(c)
            options.append({'label': c, 'code': c, 'icon': st['icon'], 'color': st['color']})
        self.hist_filter_dialog = self._ui_filter_menu('Filtrer par catégorie', options, cur_cat, self._apply_expense_filter)

    def _apply_expense_filter(self, code: str):
        self.current_exp_category = code
        if getattr(self, 'btn_exp_filter', None) and getattr(self, 'lbl_exp_filter', None):
            if code == FAM_ALL:
                self.btn_exp_filter.md_bg_color = (0.22, 0.24, 0.28, 1)
                self.lbl_exp_filter.text = 'FILTRER PAR CATÉGORIE'
            else:
                self.btn_exp_filter.md_bg_color = (0, 0.55, 0.8, 1)
                self.lbl_exp_filter.text = f'FILTRE : {code}'

        cache = getattr(self, '_exp_raw_cache', None)
        if cache and cache.get('start') == self.expense_start_date and cache.get('end') == self.expense_end_date:
            self._exp_seq = getattr(self, '_exp_seq', 0) + 1
            seq = self._exp_seq
            self.exp_list_source = []
            self.exp_page_offset = 0
            self.is_loading_more_exp = False
            if getattr(self, 'rv_expenses', None):
                self.rv_expenses.loading_lock = False
            threading.Thread(
                target=self._prepare_expenses_worker,
                args=(cache.get('data', []), code, seq),
                daemon=True,
            ).start()
        else:
            self.fetch_expenses_list()

    def open_expense_history_dialog(self, instance=None):
        from kivy.graphics import Color, RoundedRectangle
        from kivy.uix.recycleboxlayout import RecycleBoxLayout

        if getattr(self, 'expense_dialog', None):
            self.expense_dialog.dismiss()
        if getattr(self, 'history_exp_dialog', None):
            try:
                self.history_exp_dialog.dismiss()
            except Exception:
                pass
        today_str = datetime.now().strftime('%Y-%m-%d')
        self.expense_start_date = today_str
        self.expense_end_date = today_str
        self.current_exp_category = FAM_ALL
        self._exp_raw_cache = None
        self.exp_list_source = []
        self.exp_page_offset = 0
        self.is_loading_more_exp = False
        self._exp_seq = getattr(self, '_exp_seq', 0) + 1

        class _ExpenseRecycleItem(RecycleDataViewBehavior, MDCard):
            def __init__(self, **kwargs):
                super().__init__(**kwargs)
                self.orientation = 'horizontal'
                self.size_hint_y = None
                self.height = dp(96)
                self.padding = [dp(10), dp(10)]
                self.spacing = dp(10)
                self.radius = [12]
                self.elevation = 0
                self.md_bg_color = (1, 1, 1, 1)
                self.line_color = (0.89, 0.91, 0.94, 1)
                self.line_width = 1
                self.raw_data = None
                self.is_info = False

                self.icon_badge = MDFloatLayout(
                    size_hint=(None, None),
                    size=(dp(40), dp(40)),
                    pos_hint={'center_y': 0.5},
                )
                with self.icon_badge.canvas.before:
                    self._badge_bg_color = Color(0.94, 0.95, 0.97, 1)
                    self._badge_rect = RoundedRectangle(pos=self.icon_badge.pos, size=self.icon_badge.size, radius=[dp(20)])

                def _sync_badge(inst, val):
                    self._badge_rect.pos = inst.pos
                    self._badge_rect.size = inst.size

                self.icon_badge.bind(pos=_sync_badge, size=_sync_badge)

                self.ico_cat = MDIcon(
                    icon='cash-minus',
                    theme_text_color='Custom',
                    text_color=(0.80, 0.14, 0.14, 1),
                    font_size='22sp',
                    size_hint=(None, None),
                    size=(dp(24), dp(24)),
                    halign='center',
                    valign='middle',
                    pos_hint={'center_x': 0.5, 'center_y': 0.5},
                )
                self.icon_badge.add_widget(self.ico_cat)
                self.add_widget(self.icon_badge)

                info_box = MDBoxLayout(
                    orientation='vertical',
                    size_hint_x=1,
                    size_hint_y=1,
                    spacing=dp(2),
                )
                top_row = MDBoxLayout(
                    orientation='horizontal',
                    size_hint_y=None,
                    height=dp(22),
                    spacing=dp(6),
                )
                self.lbl_cat = MDLabel(
                    text='',
                    font_name='ArabicFont',
                    font_style='Subtitle2',
                    bold=True,
                    theme_text_color='Primary',
                    halign='left',
                    valign='middle',
                    max_lines=1,
                    shorten=True,
                    shorten_from='right',
                    size_hint_x=0.56,
                )
                self.lbl_cat.bind(size=lambda inst, val: setattr(inst, 'text_size', val))

                self.lbl_amt = MDLabel(
                    text='',
                    font_name='ArabicFont',
                    font_style='Subtitle2',
                    bold=True,
                    theme_text_color='Custom',
                    text_color=(0.82, 0.12, 0.12, 1),
                    halign='right',
                    valign='middle',
                    max_lines=1,
                    size_hint_x=0.44,
                )
                self.lbl_amt.bind(size=lambda inst, val: setattr(inst, 'text_size', val))
                top_row.add_widget(self.lbl_cat)
                top_row.add_widget(self.lbl_amt)
                info_box.add_widget(top_row)

                self.lbl_desc = MDLabel(
                    text='',
                    font_name='ArabicFont',
                    font_style='Caption',
                    theme_text_color='Secondary',
                    halign='left',
                    valign='center',
                    max_lines=2,
                    shorten=True,
                    shorten_from='right',
                    size_hint_y=1,
                )
                self.lbl_desc.bind(size=lambda inst, val: setattr(inst, 'text_size', val))
                info_box.add_widget(self.lbl_desc)

                self.lbl_meta = MDLabel(
                    text='',
                    font_name='ArabicFont',
                    font_style='Caption',
                    theme_text_color='Hint',
                    halign='left',
                    valign='middle',
                    max_lines=1,
                    shorten=True,
                    shorten_from='right',
                    size_hint_y=None,
                    height=dp(16),
                )
                self.lbl_meta.bind(size=lambda inst, val: setattr(inst, 'text_size', val))
                info_box.add_widget(self.lbl_meta)
                self.add_widget(info_box)

                self.acts_box = MDBoxLayout(
                    orientation='horizontal',
                    size_hint=(None, None),
                    size=(dp(74), dp(34)),
                    spacing=dp(6),
                    pos_hint={'center_y': 0.5},
                )
                self.btn_edit = MDCard(
                    size_hint=(None, None),
                    size=(dp(34), dp(34)),
                    radius=[10],
                    elevation=0,
                    md_bg_color=(0.91, 0.95, 1, 1),
                    ripple_behavior=True,
                    on_release=self._on_edit,
                )
                e_fl = MDFloatLayout()
                e_fl.add_widget(
                    MDIcon(
                        icon='pencil-outline',
                        theme_text_color='Custom',
                        text_color=(0.08, 0.45, 0.82, 1),
                        font_size='18sp',
                        size_hint=(None, None),
                        size=(dp(20), dp(20)),
                        halign='center',
                        valign='middle',
                        pos_hint={'center_x': 0.5, 'center_y': 0.5},
                    )
                )
                self.btn_edit.add_widget(e_fl)

                self.btn_del = MDCard(
                    size_hint=(None, None),
                    size=(dp(34), dp(34)),
                    radius=[10],
                    elevation=0,
                    md_bg_color=(1, 0.93, 0.93, 1),
                    ripple_behavior=True,
                    on_release=self._on_delete,
                )
                d_fl = MDFloatLayout()
                d_fl.add_widget(
                    MDIcon(
                        icon='trash-can-outline',
                        theme_text_color='Custom',
                        text_color=(0.82, 0.12, 0.12, 1),
                        font_size='18sp',
                        size_hint=(None, None),
                        size=(dp(20), dp(20)),
                        halign='center',
                        valign='middle',
                        pos_hint={'center_x': 0.5, 'center_y': 0.5},
                    )
                )
                self.btn_del.add_widget(d_fl)

                self.acts_box.add_widget(self.btn_edit)
                self.acts_box.add_widget(self.btn_del)
                self.add_widget(self.acts_box)

            def _on_edit(self, *args):
                if self.is_info or not self.raw_data:
                    return
                app = MDApp.get_running_app()
                if app:
                    if getattr(app, 'history_exp_dialog', None):
                        app.history_exp_dialog.dismiss()
                    app.open_add_expense_dialog(edit_data=self.raw_data)

            def _on_delete(self, *args):
                if self.is_info or not self.raw_data:
                    return
                app = MDApp.get_running_app()
                if app and self.raw_data.get('id') is not None:
                    app.confirm_delete_expense(self.raw_data['id'])

            def refresh_view_attrs(self, rv, index, data):
                self.index = index
                self.raw_data = data.get('raw_data')
                self.is_info = bool(data.get('is_info', False))

                self._badge_bg_color.rgba = data.get('icon_bg', [0.94, 0.95, 0.97, 1])
                self.ico_cat.icon = data.get('icon_name', 'cash-minus')
                self.ico_cat.text_color = data.get('icon_color', [0.80, 0.14, 0.14, 1])

                self.lbl_cat.text = data.get('cat_text', '')
                self.lbl_amt.text = data.get('amt_text', '')
                self.lbl_desc.text = data.get('desc_text', '')
                self.lbl_meta.text = data.get('meta_text', '')

                if self.is_info:
                    self.md_bg_color = data.get('bg_color', [0.98, 0.98, 0.99, 1])
                    self.line_color = (0.90, 0.91, 0.94, 1)
                    self.acts_box.size = (0, 0)
                    self.acts_box.opacity = 0
                    self.acts_box.disabled = True
                    self.btn_edit.disabled = True
                    self.btn_del.disabled = True
                    self.lbl_cat.size_hint_x = 1.0
                    self.lbl_amt.size_hint_x = 0.0
                    self.lbl_meta.height = 0
                    self.lbl_meta.opacity = 0
                else:
                    self.md_bg_color = data.get('bg_color', [1, 1, 1, 1])
                    self.line_color = (0.89, 0.91, 0.94, 1)
                    self.acts_box.size = (dp(74), dp(34))
                    self.acts_box.opacity = 1
                    self.acts_box.disabled = False
                    self.btn_edit.disabled = False
                    self.btn_del.disabled = False
                    self.lbl_cat.size_hint_x = 0.56
                    self.lbl_amt.size_hint_x = 0.44
                    self.lbl_meta.height = dp(16)
                    self.lbl_meta.opacity = 1

                return super().refresh_view_attrs(rv, index, {})

        class _ExpenseRecycleView(_SmoothRecycleView):
            def __init__(self, app_ref, **kwargs):
                super().__init__(**kwargs)
                self.app_ref = app_ref

            def on_scroll_y(self, instance, value):
                if getattr(self, '_restoring_scroll', False):
                    return
                if value <= 0.15 and not self.loading_lock and len(self.data) >= 15:
                    if (
                        not getattr(self.app_ref, 'is_loading_more_exp', False)
                        and getattr(self.app_ref, 'exp_page_offset', 0) < len(getattr(self.app_ref, 'exp_list_source', []))
                    ):
                        self.loading_lock = True
                        self.app_ref.load_more_expenses()

        content = MDBoxLayout(orientation='vertical', spacing=dp(10), size_hint_y=None, height=min(dp(595), Window.height * 0.82), padding=[0, dp(2), 0, 0])
        filter_card = MDCard(orientation='vertical', size_hint=(1, None), adaptive_height=True, radius=[12], elevation=0, md_bg_color=(0.96, 0.97, 0.99, 1), line_color=(0.88, 0.9, 0.94, 1), line_width=1, padding=dp(8), spacing=dp(8))

        tabs_container, self.exp_period_btns = self._ui_period_tabs(self.filter_expenses_list, self.open_expense_date_picker, include_all_time=True)
        filter_card.add_widget(tabs_container)

        self.btn_exp_filter = MDCard(orientation='horizontal', size_hint=(1, None), height=dp(38), radius=[10], elevation=0, md_bg_color=(0.22, 0.24, 0.28, 1), ripple_behavior=True, padding=[dp(12), 0], spacing=dp(8), on_release=self.open_expense_filter_menu)
        self.btn_exp_filter.add_widget(MDIcon(icon='filter-variant', theme_text_color='Custom', text_color=(1, 1, 1, 1), font_size='18sp', size_hint_x=None, width=dp(20), pos_hint={'center_y': 0.5}))
        self.lbl_exp_filter = MDLabel(text='FILTRER PAR CATÉGORIE', halign='center', valign='middle', bold=True, font_size='13sp', theme_text_color='Custom', text_color=(1, 1, 1, 1))
        self.btn_exp_filter.add_widget(self.lbl_exp_filter)
        self.btn_exp_filter.add_widget(MDIcon(icon='chevron-down', theme_text_color='Custom', text_color=(1, 1, 1, 1), font_size='20sp', size_hint_x=None, width=dp(20), pos_hint={'center_y': 0.5}))
        filter_card.add_widget(self.btn_exp_filter)

        self.lbl_exp_period = MDLabel(text='', halign='center', font_style='Caption', bold=True, theme_text_color='Secondary', size_hint_y=None, height=dp(18))
        filter_card.add_widget(self.lbl_exp_period)
        content.add_widget(filter_card)

        self.rv_expenses = _ExpenseRecycleView(self, size_hint=(1, 1))
        lm_exp = RecycleBoxLayout(
            default_size=(None, dp(96)),
            default_size_hint=(1, None),
            size_hint_y=None,
            orientation='vertical',
            spacing=dp(8),
            padding=[dp(2), dp(4)],
        )
        lm_exp.bind(minimum_height=lm_exp.setter('height'))
        lm_exp.viewclass = _ExpenseRecycleItem
        self.rv_expenses.add_widget(lm_exp)
        self.rv_expenses.viewclass = _ExpenseRecycleItem
        content.add_widget(self.rv_expenses)

        total_card = MDCard(orientation='horizontal', size_hint=(1, None), height=dp(46), radius=[12], elevation=0, md_bg_color=(1, 0.95, 0.95, 1), line_color=(0.92, 0.72, 0.72, 1), line_width=1, padding=[dp(14), 0])
        total_card.add_widget(MDLabel(text='TOTAL DÉPENSES', font_style='Caption', bold=True, theme_text_color='Custom', text_color=(0.75, 0.15, 0.15, 1), valign='middle', size_hint_x=0.45))
        self.lbl_exp_total = MDLabel(text='0,00 DA', bold=True, font_style='H6', theme_text_color='Custom', text_color=(0.82, 0.1, 0.1, 1), halign='right', valign='middle', size_hint_x=0.55)
        total_card.add_widget(self.lbl_exp_total)
        content.add_widget(total_card)

        btns = MDBoxLayout(orientation='horizontal', spacing=dp(10), size_hint=(1, None), height=dp(48))
        btns.add_widget(self._ui_card_btn('FERMER', (0.92, 0.93, 0.95, 1), text_color=(0.35, 0.35, 0.4, 1), size_hint_x=0.38, on_release=lambda x: self.history_exp_dialog.dismiss()))
        btns.add_widget(self._ui_card_btn('NOUVELLE', self.theme_cls.primary_color, icon='plus-circle-outline', size_hint_x=0.62, font_size='14sp', elevation=1, on_release=lambda x: [self.history_exp_dialog.dismiss(), self.open_add_expense_dialog()]))
        content.add_widget(btns)

        self.history_exp_dialog = MDDialog(
            title='Historique des dépenses',
            type='custom',
            content_cls=content,
            size_hint=(0.96, None),
            radius=[18, 18, 18, 18],
            buttons=[],
        )
        self._fit_dialog(self.history_exp_dialog)
        self.history_exp_dialog.open()
        self.filter_expenses_list('auj')

    def fetch_expenses_list(self):
        self._exp_seq = getattr(self, '_exp_seq', 0) + 1
        seq = self._exp_seq
        self._exp_raw_cache = None
        self.exp_list_source = []
        self.exp_page_offset = 0
        self.is_loading_more_exp = False
        if getattr(self, 'rv_expenses', None):
            self.rv_expenses.loading_lock = False
        if getattr(self, 'lbl_exp_total', None):
            self.lbl_exp_total.text = '0,00 DA'

        if not self.is_server_reachable:
            if getattr(self, 'rv_expenses', None):
                self._preserve_rv_scroll_on_append(
                    self.rv_expenses,
                    [{
                        'cat_text': 'Hors Ligne',
                        'amt_text': '',
                        'desc_text': 'Historique indisponible hors ligne.',
                        'meta_text': '',
                        'icon_name': 'wifi-off',
                        'icon_color': [0.5, 0.5, 0.5, 1],
                        'icon_bg': [0.93, 0.94, 0.96, 1],
                        'bg_color': [1, 1, 1, 1],
                        'is_info': True,
                        'raw_data': None,
                    }],
                    reset=True,
                )
            return

        if getattr(self, 'rv_expenses', None):
            self._preserve_rv_scroll_on_append(
                self.rv_expenses,
                [{
                    'cat_text': 'Chargement...',
                    'amt_text': '',
                    'desc_text': 'Veuillez patienter',
                    'meta_text': '',
                    'icon_name': 'timer-sand',
                    'icon_color': [0.5, 0.5, 0.5, 1],
                    'icon_bg': [0.94, 0.95, 0.97, 1],
                    'bg_color': [1, 1, 1, 1],
                    'is_info': True,
                    'raw_data': None,
                }],
                reset=True,
            )

        req_start = self.expense_start_date
        req_end = self.expense_end_date
        url = f'{self.api_base}/api/get_expenses?start_date={req_start}&end_date={req_end}'

        def _on_ok(req, res):
            if seq != getattr(self, '_exp_seq', 0):
                return
            if not isinstance(res, dict) or res.get('status') != 'success':
                self.notify('Erreur de chargement des dépenses.', 'error')
                if getattr(self, 'rv_expenses', None):
                    self._preserve_rv_scroll_on_append(
                        self.rv_expenses,
                        [{
                            'cat_text': 'Erreur',
                            'amt_text': '',
                            'desc_text': 'Erreur de chargement des dépenses.',
                            'meta_text': '',
                            'icon_name': 'alert-circle-outline',
                            'icon_color': [0.82, 0.12, 0.12, 1],
                            'icon_bg': [1, 0.93, 0.93, 1],
                            'bg_color': [1, 1, 1, 1],
                            'is_info': True,
                            'raw_data': None,
                        }],
                        reset=True,
                    )
                return

            raw_list = res.get('data', [])
            self._exp_raw_cache = {'start': req_start, 'end': req_end, 'data': raw_list}
            cat_filter = getattr(self, 'current_exp_category', FAM_ALL)
            threading.Thread(
                target=self._prepare_expenses_worker,
                args=(raw_list, cat_filter, seq),
                daemon=True,
            ).start()

        def _on_fail(req, err):
            if seq != getattr(self, '_exp_seq', 0):
                return
            self.notify('Erreur réseau', 'error')
            if getattr(self, 'rv_expenses', None):
                self._preserve_rv_scroll_on_append(
                    self.rv_expenses,
                    [{
                        'cat_text': 'Erreur',
                        'amt_text': '',
                        'desc_text': 'Erreur de connexion serveur.',
                        'meta_text': '',
                        'icon_name': 'wifi-off',
                        'icon_color': [0.82, 0.12, 0.12, 1],
                        'icon_bg': [1, 0.93, 0.93, 1],
                        'bg_color': [1, 1, 1, 1],
                        'is_info': True,
                        'raw_data': None,
                    }],
                    reset=True,
                )

        UrlRequest(url, on_success=_on_ok, on_failure=_on_fail, on_error=_on_fail, timeout=6)

    def _prepare_expenses_worker(self, raw_data: list, cat_filter: str, seq: int):
        total = Decimal('0.00')
        entries = []
        for item in raw_data or []:
            if seq != getattr(self, '_exp_seq', 0):
                return
            cat_raw = str(item.get('category', 'Autre') or 'Autre')
            if cat_filter != FAM_ALL and cat_raw.strip() != cat_filter:
                continue
            amt = FinancialEngine.to_decimal(item.get('amount', 0))
            total += amt
            entries.append({'_server_raw': item, '_amt': amt, '_cat_raw': cat_raw})

        if not entries:
            entries.append({
                '_preformatted': {
                    'cat_text': 'Information',
                    'amt_text': '',
                    'desc_text': 'Aucune dépense sur cette période.',
                    'meta_text': '',
                    'icon_name': 'receipt-text-outline',
                    'icon_color': [0.5, 0.5, 0.5, 1],
                    'icon_bg': [0.93, 0.94, 0.96, 1],
                    'bg_color': [0.98, 0.98, 0.99, 1],
                    'is_info': True,
                    'raw_data': None,
                }
            })

        self._apply_expenses_source(entries, total, seq)

    @mainthread
    def _apply_expenses_source(self, source_entries: list, total: Decimal, seq: int):
        if seq != getattr(self, '_exp_seq', 0):
            return
        if not getattr(self, 'history_exp_dialog', None) or not self.history_exp_dialog.parent:
            return
        if getattr(self, 'lbl_exp_total', None):
            self.lbl_exp_total.text = FinancialEngine.format_money(total)
        self.exp_list_source = source_entries
        self.exp_page_offset = 0
        self.is_loading_more_exp = False
        if getattr(self, 'rv_expenses', None):
            self.rv_expenses.loading_lock = False
            self.rv_expenses.refresh_from_data()
        self.load_more_expenses(reset=True)

    def load_more_expenses(self, reset: bool = False):
        if getattr(self, 'is_loading_more_exp', False) and not reset:
            return
        if reset:
            self.exp_page_offset = 0
            self.is_loading_more_exp = False
            if getattr(self, 'rv_expenses', None):
                self.rv_expenses.loading_lock = False
                self.rv_expenses.scroll_y = 1.0
                self.rv_expenses.data = []

        src = getattr(self, 'exp_list_source', [])
        total_items = len(src)
        if self.exp_page_offset >= total_items:
            self.is_loading_more_exp = False
            if getattr(self, 'rv_expenses', None):
                self.rv_expenses.loading_lock = False
            return

        self.is_loading_more_exp = True
        start = self.exp_page_offset
        batch_size = getattr(self, 'batch_size', 50)
        end = min(start + batch_size, total_items)
        batch = src[start:end]
        seq = getattr(self, '_exp_seq', 0)
        threading.Thread(
            target=self._process_expenses_batch,
            args=(batch, reset, len(batch), seq),
            daemon=True,
        ).start()

    def _process_expenses_batch(self, batch: list, reset: bool, batch_len: int, seq: int):
        rv_data = []
        for entry in batch:
            try:
                if seq != getattr(self, '_exp_seq', 0):
                    return
                if '_preformatted' in entry:
                    rv_data.append(entry['_preformatted'])
                    continue
                item = entry['_server_raw']
                amt = entry['_amt']
                cat_raw = entry['_cat_raw']
                desc_raw = str(item.get('description', '-') or '-')
                user_raw = str(item.get('user', '') or '')
                st = get_expense_style(cat_raw)
                rv_data.append({
                    'cat_text': self.fix_text(cat_raw),
                    'amt_text': FinancialEngine.format_money(amt),
                    'desc_text': self.fix_text(desc_raw),
                    'meta_text': f"{item.get('date', '')} | {self.fix_text(user_raw)}",
                    'icon_name': st['icon'],
                    'icon_color': list(st['color']),
                    'icon_bg': list(st['bg']),
                    'bg_color': [1, 1, 1, 1],
                    'is_info': False,
                    'raw_data': item,
                })
            except Exception:
                continue
        self._append_expenses_to_rv(rv_data, reset, batch_len, seq)

    @mainthread
    def _append_expenses_to_rv(self, new_data: list, reset: bool, consumed_len: int, seq: int):
        if seq != getattr(self, '_exp_seq', 0):
            return
        if not getattr(self, 'rv_expenses', None) or not getattr(self, 'history_exp_dialog', None) or not self.history_exp_dialog.parent:
            self.is_loading_more_exp = False
            return
        if reset:
            self.exp_page_offset = consumed_len
        else:
            self.exp_page_offset += consumed_len
        self._preserve_rv_scroll_on_append(self.rv_expenses, new_data, reset)
        self.is_loading_more_exp = False

    def confirm_delete_expense(self, exp_id: int):
        def _do_delete():
            def _on_ok(req, res):
                if isinstance(res, dict) and res.get('status') == 'success':
                    self.notify('Dépense supprimée', 'success')
                    self.fetch_expenses_list()
                    self.fetch_admin_stats(show_notification=False)
                else:
                    self.notify('Erreur lors de la suppression.', 'error')

            UrlRequest(f'{self.api_base}/api/delete_expense', req_body=json.dumps({'id': exp_id}), method='POST', on_success=_on_ok, timeout=6)

        self.del_exp_dialog = self._ui_confirm_dialog(
            title='Confirmer la suppression',
            message='Voulez-vous vraiment supprimer cette dépense ?\nCette action est irréversible.',
            confirm_text='SUPPRIMER',
            icon='trash-can-outline',
            confirm_icon='trash-can-outline',
            on_confirm=_do_delete,
        )

    def fetch_entities(self, entity_type: str):
        encoded_user = urllib.parse.quote(self.current_user_name)
        UrlRequest(
            f'{self.api_base}/api/entities?type={entity_type}&username={encoded_user}',
            on_success=lambda r, x: self._on_entities_loaded(entity_type, x),
        )

    def _on_entities_loaded(self, entity_type: str, data):
        entities = data if isinstance(data, list) else []
        key = 'clients' if entity_type == 'account' else 'suppliers'
        if entity_type == 'account':
            self.all_clients = entities
        else:
            self.all_suppliers = entities
        Clock.schedule_once(lambda dt: self.cache_store.put(key, data=entities), 0.1)
        if getattr(self, 'mgmt_dialog', None) and self.mgmt_dialog.parent and self.current_entity_type_mgmt == entity_type:
            self.filter_entities_for_manager(self.entity_search.get_value() if hasattr(self, 'entity_search') else '')

    def update_local_entity_balance(self, entity_id, change_amount: float):
        if not entity_id:
            return
        for is_client, data_list in ((True, self.all_clients), (False, self.all_suppliers)):
            target = next((e for e in data_list if e.get('id') == entity_id), None)
            if target:
                new_bal = FinancialEngine.quantize_money(FinancialEngine.to_decimal(target.get('balance', 0)) + FinancialEngine.to_decimal(change_amount))
                target['balance'] = float(new_bal)
                self.cache_store.put('clients' if is_client else 'suppliers', data=data_list)
                break

    def open_entity_manager(self, entity_type: str):
        if not self.is_admin_mode:
            return
        self.current_entity_type_mgmt = entity_type
        self.current_entity_sort = 'name'
        self._mgmt_search_seq = getattr(self, '_mgmt_search_seq', 0) + 1
        seq = self._mgmt_search_seq
        if self.is_server_reachable:
            self.fetch_entities(entity_type)
        else:
            key = 'clients' if entity_type == 'account' else 'suppliers'
            if self.cache_store.exists(key):
                data = self.cache_store.get(key).get('data', [])
                if entity_type == 'account':
                    self.all_clients = data
                else:
                    self.all_suppliers = data

        content = MDBoxLayout(
            orientation='vertical',
            spacing=dp(10),
            size_hint_y=None,
            height=min(dp(595), Window.height * 0.82),
            padding=[0, dp(2), 0, 0],
        )
        search_row = MDBoxLayout(orientation='horizontal', spacing=dp(8), size_hint=(1, None), height=dp(54))
        search_card = MDCard(
            orientation='horizontal',
            size_hint_x=1,
            radius=[12],
            elevation=0,
            md_bg_color=(0.95, 0.96, 0.98, 1),
            line_color=(0.86, 0.88, 0.93, 1),
            line_width=1,
            padding=[dp(12), dp(2), dp(8), dp(2)],
            spacing=dp(8),
        )
        search_card.add_widget(MDIcon(icon='magnify', theme_text_color='Secondary', font_size='20sp', size_hint_x=None, width=dp(22), pos_hint={'center_y': 0.5}))
        self.entity_search = SmartTextField(
            hint_text='Rechercher par nom ou tél...',
            mode='line',
            active_line=False,
            line_color_normal=(0, 0, 0, 0),
            line_color_focus=(0, 0, 0, 0),
            pos_hint={'center_y': 0.5},
        )
        self.entity_search.bind(text=lambda inst, text: self.filter_entities_for_manager(text))
        search_card.add_widget(self.entity_search)
        self._bind_card_focus(search_card, self.entity_search)

        self.btn_sort_entity = self._ui_icon_pill(
            'sort-alphabetical-variant',
            (0.94, 0.95, 0.97, 1),
            (0.2, 0.2, 0.25, 1),
            on_release=self.toggle_entity_sort,
            size_dp=50,
            radius=12,
            icon_size='22sp',
            border_color=(0.86, 0.88, 0.93, 1),
        )
        search_row.add_widget(search_card)
        search_row.add_widget(self.btn_sort_entity)
        content.add_widget(search_row)

        self.rv_mgmt_entity = MgmtEntityRecycleView()
        self.rv_mgmt_entity.size_hint_y = 1
        content.add_widget(self.rv_mgmt_entity)

        btns = MDBoxLayout(orientation='horizontal', spacing=dp(10), size_hint=(1, None), height=dp(48))
        btns.add_widget(
            self._ui_card_btn(
                'FERMER',
                (0.92, 0.93, 0.95, 1),
                text_color=(0.35, 0.35, 0.4, 1),
                size_hint_x=0.35,
                on_release=lambda *a: self.mgmt_dialog.dismiss() if getattr(self, 'mgmt_dialog', None) else None,
            )
        )
        btns.add_widget(
            self._ui_card_btn(
                'AJOUTER NOUVEAU',
                (0.0, 0.62, 0.25, 1),
                icon='account-plus-outline',
                size_hint_x=0.65,
                font_size='14sp',
                elevation=1,
                on_release=lambda x: self.show_add_edit_entity_dialog(None),
            )
        )
        content.add_widget(btns)

        self.mgmt_dialog = MDDialog(
            title='Gestion Clients' if entity_type == 'account' else 'Gestion Fournisseurs',
            type='custom',
            content_cls=content,
            size_hint=(0.96, None),
            radius=[18, 18, 18, 18],
            buttons=[],
        )
        self._fit_dialog(self.mgmt_dialog)
        self.mgmt_dialog.open()
        source = self.all_clients if entity_type == 'account' else self.all_suppliers
        self.populate_entity_manager_list(source, seq=seq)

    def toggle_entity_sort(self, instance):
        if getattr(self, 'current_entity_sort', 'name') == 'name':
            self.current_entity_sort = 'balance'
            instance._ico.icon = 'sort-numeric-descending'
            instance.md_bg_color = (0.8, 0.9, 1, 1)
            self.notify('Tri : Par solde décroissant', 'info')
        else:
            self.current_entity_sort = 'name'
            instance._ico.icon = 'sort-alphabetical-variant'
            instance.md_bg_color = (0.94, 0.95, 0.97, 1)
            self.notify('Tri : Alphabétique (A-Z)', 'info')
        self.filter_entities_for_manager(self.entity_search.get_value() if hasattr(self, 'entity_search') else '')

    def filter_entities_for_manager(self, text_arg: str):
        query = self.entity_search.get_value() if hasattr(self, 'entity_search') else text_arg
        if self._entity_search_event:
            self._entity_search_event.cancel()
        self._mgmt_search_seq = getattr(self, '_mgmt_search_seq', 0) + 1
        seq = self._mgmt_search_seq
        self._entity_search_event = Clock.schedule_once(
            lambda dt, q=query, s=seq: threading.Thread(target=self._mgmt_search_worker, args=(q, s), daemon=True).start(),
            0.22,
        )

    def _mgmt_search_worker(self, text: str, seq: int = None):
        if seq is not None and seq != getattr(self, '_mgmt_search_seq', 0):
            return
        source = list(self.all_clients if self.current_entity_type_mgmt == 'account' else self.all_suppliers)
        if not text:
            self.populate_entity_manager_list(source, seq=seq)
            return
        txt = text.lower()
        filtered = [e for e in source if txt in str(e.get('name', '')).lower() or txt in str(e.get('phone', '')).lower()]
        if seq is not None and seq != getattr(self, '_mgmt_search_seq', 0):
            return
        self.populate_entity_manager_list(filtered, seq=seq)

    @mainthread
    def populate_entity_manager_list(self, entities: list, seq: int = None):
        if seq is not None and seq != getattr(self, '_mgmt_search_seq', 0):
            return
        if not getattr(self, 'mgmt_dialog', None) or not self.mgmt_dialog.parent:
            return
        if getattr(self, 'current_entity_sort', 'name') == 'balance':
            sorted_entities = sorted(entities, key=lambda x: FinancialEngine.to_decimal(x.get('balance', 0)), reverse=True)
        else:
            sorted_entities = sorted(entities, key=lambda x: str(x.get('name', '')).lower())

        rv_data = []
        for e in sorted_entities:
            name = e.get('name', '')
            if ServerProtocol.is_default_entity_name(name):
                continue
            bal = FinancialEngine.to_decimal(e.get('balance', 0))
            col_hex = 'D50000' if bal > 0 else '00C853'
            rv_data.append({
                'raw_name': name,
                'balance_text': f'Solde : [color={col_hex}][b]{FinancialEngine.format_money(bal)}[/b][/color]',
                'bg_color': [1, 1, 1, 1],
                'raw_data': e,
            })
        if hasattr(self, 'rv_mgmt_entity'):
            self._preserve_rv_scroll_on_append(self.rv_mgmt_entity, rv_data, reset=True)

    def start_direct_payment_from_manager(self, entity: dict):
        self.selected_entity = entity
        self.current_mode = 'client_payment' if self.current_entity_type_mgmt == 'account' else 'supplier_payment'
        self.editing_transaction_key = None
        self.current_editing_server_id = None
        self.current_editing_date = None
        self.temp_note = ''
        self.show_simple_payment_dialog()

    def open_entity_edit_menu(self, entity: dict):
        if getattr(self, 'options_dialog', None):
            try:
                self.options_dialog.dismiss()
            except Exception:
                pass
        content = MDBoxLayout(orientation='vertical', spacing=dp(10), size_hint_y=None, adaptive_height=True, padding=[dp(2), dp(6), dp(2), dp(2)])

        row = MDBoxLayout(orientation='horizontal', spacing=dp(10), size_hint=(1, None), height=dp(48))
        row.add_widget(
            self._ui_card_btn(
                'Modifier',
                (0.1, 0.45, 0.85, 1),
                icon='pencil-outline',
                size_hint_x=0.5,
                height=48,
                on_release=lambda x: [self.options_dialog.dismiss(), self.show_add_edit_entity_dialog(entity)],
            )
        )
        row.add_widget(
            self._ui_card_btn(
                'Supprimer',
                (1, 0.93, 0.93, 1),
                text_color=(0.85, 0.12, 0.12, 1),
                icon='trash-can-outline',
                size_hint_x=0.5,
                height=48,
                border_color=(0.88, 0.22, 0.22, 1),
                on_release=lambda x: self.confirm_delete_entity(entity),
            )
        )
        content.add_widget(row)

        content.add_widget(
            self._ui_card_btn(
                'FERMER',
                (0.92, 0.93, 0.95, 1),
                text_color=(0.35, 0.35, 0.4, 1),
                height=44,
                on_release=lambda *a: self.options_dialog.dismiss() if getattr(self, 'options_dialog', None) else None,
            )
        )

        self.options_dialog = MDDialog(
            title=self.fix_text(entity['name']),
            type='custom',
            content_cls=content,
            size_hint=(0.90, None),
            radius=[18, 18, 18, 18],
            buttons=[],
        )
        self._fit_dialog(self.options_dialog)
        self.options_dialog.open()

    def show_add_edit_entity_dialog(self, entity=None):
        if not self.is_server_reachable:
            self._ui_info_dialog(title='Hors Ligne', message='Gestion des fiches impossible en mode hors ligne.', icon='wifi-off', markup=False)
            return

        is_edit = entity is not None
        is_client = self.current_entity_type_mgmt == 'account'
        dlg_title = (
            ('Modifier Client' if is_edit else 'Nouveau Client')
            if is_client
            else ('Modifier Fournisseur' if is_edit else 'Nouveau Fournisseur')
        )

        content = MDBoxLayout(
            orientation='vertical',
            spacing=dp(10),
            size_hint_y=None,
            adaptive_height=True,
            padding=[0, dp(4), 0, dp(2)],
        )

        card_info = self._ui_section_card(
            (1, 1, 1, 1),
            (0.88, 0.90, 0.94, 1),
            'account-box-outline' if is_client else 'truck-outline',
            'Informations Essentielles',
        )

        c_name = MDCard(orientation='horizontal', size_hint=(1, None), height=dp(62), radius=[10], elevation=0, md_bg_color=(0.97, 0.98, 0.99, 1), line_color=(0.86, 0.88, 0.93, 1), line_width=1, padding=[dp(10), dp(4)], spacing=dp(8))
        c_name.add_widget(MDIcon(icon='account', theme_text_color='Secondary', font_size='20sp', size_hint_x=None, width=dp(22), pos_hint={'center_y': 0.5}))
        f_name = SmartTextField(text=entity.get('name', '') if is_edit else '', hint_text='Nom Complet *', required=True, mode='line', active_line=False, line_color_normal=(0, 0, 0, 0), line_color_focus=(0, 0, 0, 0), pos_hint={'center_y': 0.5})
        c_name.add_widget(f_name)
        self._bind_card_focus(c_name, f_name)

        f_phone = None

        def _phone_input_filter(substring, from_undo):
            clean = ''.join(ch for ch in str(substring) if ch in '0123456789+- /()')
            if not clean:
                return ''
            cur_len = len(f_phone.get_value()) if f_phone is not None else 0
            remaining = max(0, 50 - cur_len)
            return clean[:remaining]

        c_phone = MDCard(orientation='horizontal', size_hint=(1, None), height=dp(62), radius=[10], elevation=0, md_bg_color=(0.97, 0.98, 0.99, 1), line_color=(0.86, 0.88, 0.93, 1), line_width=1, padding=[dp(10), dp(4)], spacing=dp(8))
        c_phone.add_widget(MDIcon(icon='phone', theme_text_color='Secondary', font_size='20sp', size_hint_x=None, width=dp(22), pos_hint={'center_y': 0.5}))
        f_phone = SmartTextField(
            text=entity.get('phone', '') if is_edit else '',
            hint_text='Téléphone',
            input_filter=_phone_input_filter,
            input_type='tel',
            mode='line',
            active_line=False,
            line_color_normal=(0, 0, 0, 0),
            line_color_focus=(0, 0, 0, 0),
            pos_hint={'center_y': 0.5},
        )
        c_phone.add_widget(f_phone)
        self._bind_card_focus(c_phone, f_phone)

        c_addr = MDCard(orientation='horizontal', size_hint=(1, None), height=dp(62), radius=[10], elevation=0, md_bg_color=(0.97, 0.98, 0.99, 1), line_color=(0.86, 0.88, 0.93, 1), line_width=1, padding=[dp(10), dp(4)], spacing=dp(8))
        c_addr.add_widget(MDIcon(icon='map-marker', theme_text_color='Secondary', font_size='20sp', size_hint_x=None, width=dp(22), pos_hint={'center_y': 0.5}))
        f_address = SmartTextField(text=entity.get('address', '') if is_edit else '', hint_text='Adresse', mode='line', active_line=False, line_color_normal=(0, 0, 0, 0), line_color_focus=(0, 0, 0, 0), pos_hint={'center_y': 0.5})
        c_addr.add_widget(f_address)
        self._bind_card_focus(c_addr, f_address)

        card_info.add_widget(c_name)
        card_info.add_widget(c_phone)
        card_info.add_widget(c_addr)
        content.add_widget(card_info)

        def _save(x):
            name_val = f_name.get_value().strip()
            if not name_val:
                f_name.error = True
                self.notify('Nom obligatoire', 'error')
                return
            phone_val = f_phone.get_value().strip()
            if phone_val and not re.fullmatch(r'[0-9+\-\s/()]{1,50}', phone_val):
                f_phone.error = True
                self.notify('Téléphone invalide : chiffres et + - / uniquement', 'error')
                return

            payload = {
                'action': 'update' if is_edit else 'add',
                'type': self.current_entity_type_mgmt,
                'name': name_val,
                'phone': phone_val,
                'address': f_address.get_value().strip(),
                'id': entity.get('id') if is_edit else None,
            }

            def _on_ok(req, res):
                if isinstance(res, dict) and res.get('status') == 'success':
                    if getattr(self, 'ae_dialog', None):
                        self.ae_dialog.dismiss()
                    self.notify('Opération réussie', 'success')
                    self.fetch_entities(self.current_entity_type_mgmt)
                else:
                    msg = ServerProtocol.translate_server_error_fr(res.get('message', '') if isinstance(res, dict) else '')
                    self.show_server_error_dialog('Refus du serveur', msg)

            def _on_fail(req, err):
                _, msg = ApiClient.extract_error_message(req, err)
                self.show_server_error_dialog('Erreur serveur', msg)

            UrlRequest(
                f'{self.api_base}/api/manage_entity',
                req_body=json.dumps(payload),
                method='POST',
                on_success=_on_ok,
                on_failure=_on_fail,
                on_error=_on_fail,
            )

        btns = MDBoxLayout(orientation='horizontal', spacing=dp(10), size_hint=(1, None), height=dp(48))
        btns.add_widget(self._ui_card_btn('ANNULER', (0.92, 0.93, 0.95, 1), text_color=(0.35, 0.35, 0.4, 1), size_hint_x=0.35, on_release=lambda *a: self.ae_dialog.dismiss() if getattr(self, 'ae_dialog', None) else None))
        btns.add_widget(self._ui_card_btn('ENREGISTRER', (0.0, 0.62, 0.25, 1), icon='check-circle-outline', size_hint_x=0.65, font_size='15sp', elevation=1, on_release=_save))
        content.add_widget(btns)

        self.ae_dialog = MDDialog(
            title=dlg_title,
            type='custom',
            content_cls=content,
            size_hint=(0.94, None),
            radius=[18, 18, 18, 18],
            buttons=[],
        )
        self._fit_dialog(self.ae_dialog)
        self.ae_dialog.open()
        Clock.schedule_once(lambda dt: setattr(f_name, 'focus', True), 0.3)

    def confirm_delete_entity(self, entity: dict):
        if getattr(self, 'options_dialog', None):
            self.options_dialog.dismiss()
        if not self.is_server_reachable:
            self._ui_info_dialog(title='Hors Ligne', message='Suppression impossible en mode hors ligne.', icon='wifi-off', markup=False)
            return

        def _do_delete():
            payload = {'action': 'delete', 'id': entity['id'], 'type': self.current_entity_type_mgmt}

            def _on_ok(req, res):
                if isinstance(res, dict) and res.get('status') == 'success':
                    self.notify(res.get('message', 'Compte supprimé'), 'success')
                    self.fetch_entities(self.current_entity_type_mgmt)
                else:
                    msg = ServerProtocol.translate_server_error_fr(res.get('message', '') if isinstance(res, dict) else '')
                    self.show_server_error_dialog('Suppression impossible', msg)

            def _on_fail(req, err):
                _, msg = ApiClient.extract_error_message(req, err)
                self.show_server_error_dialog('Suppression impossible', msg)

            UrlRequest(f'{self.api_base}/api/manage_entity', req_body=json.dumps(payload), method='POST', on_success=_on_ok, on_failure=_on_fail, on_error=_on_fail)

        self.del_conf_dialog = self._ui_confirm_dialog(
            title='Confirmation',
            message=f"Voulez-vous vraiment supprimer {self.fix_text(entity['name'])} ?\nCette action est irréversible.",
            confirm_text='SUPPRIMER',
            icon='account-remove-outline',
            confirm_icon='trash-can-outline',
            on_confirm=_do_delete,
        )

    def show_simple_payment_dialog(self, amount=None):
        if not self.selected_entity:
            return
        self.temp_note = ''
        is_client = self.current_mode in ('client_payment', 'client_pay')
        title = 'Versement Client' if is_client else 'Règlement Fournisseur'
        theme_col = (0.0, 0.62, 0.25, 1) if is_client else (0.85, 0.42, 0.0, 1)
        soft_bg = (0.95, 0.99, 0.96, 1) if is_client else (1.0, 0.97, 0.93, 1)

        content = MDBoxLayout(orientation='vertical', spacing=dp(10), size_hint_y=None, adaptive_height=True, padding=[dp(2), dp(6), dp(2), dp(2)])

        header_box = MDBoxLayout(orientation='vertical', size_hint_y=None, adaptive_height=True, spacing=dp(2))
        lbl_ent = self._ui_wrap_label(self.fix_text(self.selected_entity['name']), font_style='H6', halign='center', bold=True, theme_color='Primary', min_h=26)
        lbl_ent.max_lines = 2
        header_box.add_widget(lbl_ent)
        if 'balance' in self.selected_entity:
            cur_bal = FinancialEngine.to_decimal(self.selected_entity.get('balance', 0))
            bal_col = (0.82, 0.1, 0.1, 1) if cur_bal > 0 else (0.0, 0.6, 0.2, 1)
            header_box.add_widget(MDLabel(text=f'Solde actuel : {FinancialEngine.format_money(cur_bal)}', halign='center', font_style='Caption', bold=True, theme_text_color='Custom', text_color=bal_col, size_hint_y=None, height=dp(18)))
        content.add_widget(header_box)

        val_str = FinancialEngine.format_qty(amount) if amount else ''
        amount_card = MDCard(orientation='vertical', size_hint=(1, None), height=dp(92), radius=[14], elevation=0, md_bg_color=soft_bg, line_color=theme_col, line_width=1.3, padding=[dp(14), dp(8), dp(14), dp(8)])
        self.txt_simple_amount = NoMenuTextField(
            text=val_str,
            hint_text='Montant (DA)',
            font_size='38sp',
            halign='center',
            readonly=True,
            mode='line',
            line_color_normal=(0, 0, 0, 0),
            line_color_focus=(0, 0, 0, 0),
            pos_hint={'center_y': 0.5},
        )
        self.txt_simple_amount.theme_text_color = 'Custom'
        self.txt_simple_amount.get_value = lambda: self.txt_simple_amount.text

        def _sync_amount_color():
            is_neg = self.txt_simple_amount.text.startswith('-')
            col = (0.82, 0.1, 0.1, 1) if is_neg else (0.08, 0.1, 0.12, 1)
            self.txt_simple_amount.text_color_normal = col
            self.txt_simple_amount.text_color_focus = col

        _sync_amount_color()
        amount_card.add_widget(self.txt_simple_amount)
        content.add_widget(amount_card)

        def _bkspc(x=None):
            if self.txt_simple_amount.text:
                self.txt_simple_amount.text = self.txt_simple_amount.text[:-1]
            _sync_amount_color()

        def _clear_all(x=None):
            self.txt_simple_amount.text = ''
            _sync_amount_color()

        def _digit(d: str):
            cur_txt = self.txt_simple_amount.text
            if d == '.':
                if '.' not in cur_txt:
                    self.txt_simple_amount.text = '0.' if not cur_txt else ('-0.' if cur_txt == '-' else f'{cur_txt}.')
            elif d == '-':
                self.txt_simple_amount.text = cur_txt[1:] if cur_txt.startswith('-') else f'-{cur_txt}'
            elif cur_txt == '0':
                self.txt_simple_amount.text = d
            elif cur_txt == '-0':
                self.txt_simple_amount.text = f'-{d}'
            else:
                self.txt_simple_amount.text = cur_txt + d
            _sync_amount_color()

        tools_row = MDBoxLayout(orientation='horizontal', size_hint=(1, None), height=dp(42), spacing=dp(8))
        if not self.editing_transaction_key:
            self.btn_note_icon = self._ui_card_btn(
                'Note',
                (0, 0.6, 0.2, 1) if self.temp_note else (0.22, 0.24, 0.28, 1),
                icon='note-edit-outline',
                size_hint_x=0.52,
                height=42,
                radius=10,
                on_release=self.open_note_input,
            )
            tools_row.add_widget(self.btn_note_icon)
        btn_clear = self._ui_card_btn(
            'C',
            (0.92, 0.93, 0.95, 1),
            text_color=(0.25, 0.25, 0.3, 1),
            size_hint_x=0.24 if not self.editing_transaction_key else 0.5,
            height=42,
            radius=10,
            font_size='18sp',
            on_release=_clear_all,
        )
        btn_del = MDCard(
            size_hint_x=0.24 if not self.editing_transaction_key else 0.5,
            size_hint_y=None,
            height=dp(42),
            radius=[10],
            elevation=0,
            md_bg_color=(0.9, 0.15, 0.15, 1),
            ripple_behavior=True,
            on_release=_bkspc,
        )
        del_fl = MDFloatLayout()
        del_fl.add_widget(MDIcon(icon='backspace-outline', theme_text_color='Custom', text_color=(1, 1, 1, 1), font_size='22sp', size_hint=(None, None), size=(dp(24), dp(24)), halign='center', valign='middle', pos_hint={'center_x': 0.5, 'center_y': 0.5}))
        btn_del.add_widget(del_fl)
        tools_row.add_widget(btn_clear)
        tools_row.add_widget(btn_del)
        content.add_widget(tools_row)

        grid_h = min(dp(236), max(dp(188), Window.height * 0.29))
        grid = MDGridLayout(cols=3, spacing=dp(8), size_hint=(1, None), height=grid_h)
        for key in ('7', '8', '9', '4', '5', '6', '1', '2', '3', '-', '0', '.'):
            if key == '-':
                btn = MDCard(
                    orientation='vertical',
                    md_bg_color=(1, 0.89, 0.89, 1),
                    line_color=(0.92, 0.62, 0.62, 1),
                    line_width=1,
                    elevation=1,
                    radius=[12],
                    ripple_behavior=True,
                    padding=[dp(4), dp(6), dp(4), dp(6)],
                    spacing=dp(2),
                    on_release=lambda x, k=key: _digit(k),
                )
                btn.add_widget(MDBoxLayout())
                btn.add_widget(MDIcon(icon='minus-thick', font_size='22sp', size_hint=(None, None), size=(dp(24), dp(24)), halign='center', valign='middle', pos_hint={'center_x': 0.5}, theme_text_color='Custom', text_color=(0.8, 0, 0, 1)))
                btn.add_widget(MDLabel(text='Crédit Initial', font_style='Caption', bold=True, halign='center', theme_text_color='Custom', text_color=(0.8, 0, 0, 1), adaptive_height=True))
                btn.add_widget(MDBoxLayout())
            else:
                btn = MDCard(
                    md_bg_color=(0.97, 0.97, 0.98, 1),
                    line_color=(0.88, 0.89, 0.92, 1),
                    line_width=1,
                    elevation=1,
                    radius=[12],
                    ripple_behavior=True,
                    on_release=lambda x, k=key: _digit(k),
                )
                btn.add_widget(MDLabel(text=key, halign='center', valign='middle', font_size='25sp', bold=True, theme_text_color='Custom', text_color=(0.12, 0.14, 0.18, 1)))
            grid.add_widget(btn)
        content.add_widget(grid)

        btns = MDBoxLayout(orientation='horizontal', spacing=dp(8), size_hint=(1, None), height=dp(52), padding=[0, dp(4), 0, 0])
        btns.add_widget(self._ui_card_btn('ANNULER', (0.92, 0.93, 0.95, 1), text_color=(0.35, 0.35, 0.4, 1), size_hint_x=0.34, height=52, on_release=lambda x: self.simple_pay_dialog.dismiss()))
        btns.add_widget(self._ui_card_btn('VALIDER', theme_col, icon='check-circle-outline', size_hint_x=0.66, height=52, font_size='16sp', elevation=2, on_release=self.submit_simple_payment))
        content.add_widget(btns)

        self.simple_pay_dialog = MDDialog(
            title=title,
            type='custom',
            content_cls=content,
            size_hint=(0.94, None),
            radius=[18, 18, 18, 18],
            buttons=[],
        )
        self._fit_dialog(self.simple_pay_dialog)
        self.simple_pay_dialog.open()

    def open_note_input(self, instance):
        if getattr(self, 'note_dialog', None):
            try:
                self.note_dialog.dismiss()
            except Exception:
                pass
        content = MDBoxLayout(orientation='vertical', spacing=dp(12), size_hint_y=None, adaptive_height=True, padding=[0, dp(4), 0, 0])
        note_card = MDCard(orientation='horizontal', size_hint=(1, None), height=dp(64), radius=[12], elevation=0, md_bg_color=(0.96, 0.97, 0.99, 1), line_color=(0.86, 0.88, 0.93, 1), line_width=1, padding=[dp(12), dp(4)], spacing=dp(8))
        note_card.add_widget(MDIcon(icon='note-text-outline', theme_text_color='Secondary', font_size='20sp', size_hint=(None, None), size=(dp(22), dp(22)), pos_hint={'center_y': 0.5}))
        note_field = SmartTextField(text=self.temp_note, hint_text='Entrez une note (optionnelle)', mode='line', active_line=False, line_color_normal=(0, 0, 0, 0), line_color_focus=(0, 0, 0, 0), pos_hint={'center_y': 0.5})
        note_card.add_widget(note_field)
        self._bind_card_focus(note_card, note_field)
        content.add_widget(note_card)

        def _save_note(x):
            self.temp_note = note_field.get_value().strip()
            if getattr(self, 'btn_note_icon', None):
                self.btn_note_icon.md_bg_color = (0, 0.6, 0.2, 1) if self.temp_note else (0.22, 0.24, 0.28, 1)
            self.note_dialog.dismiss()

        def _clear_note(x):
            self.temp_note = ''
            if getattr(self, 'btn_note_icon', None):
                self.btn_note_icon.md_bg_color = (0.22, 0.24, 0.28, 1)
            self.note_dialog.dismiss()

        btns = MDBoxLayout(orientation='horizontal', spacing=dp(8), size_hint=(1, None), height=dp(46))
        btns.add_widget(self._ui_card_btn('ANNULER', (0.92, 0.93, 0.95, 1), text_color=(0.35, 0.35, 0.4, 1), size_hint_x=0.35, height=46, on_release=lambda x: self.note_dialog.dismiss()))
        btns.add_widget(self._ui_icon_pill('trash-can-outline', (1, 0.93, 0.93, 1), (0.82, 0.14, 0.14, 1), on_release=_clear_note, border_color=(0.94, 0.78, 0.78, 1), size_dp=46, radius=12))
        btns.add_widget(self._ui_card_btn('OK', (0.0, 0.62, 0.25, 1), icon='check-circle-outline', size_hint_x=0.65, height=46, elevation=1, on_release=_save_note))
        content.add_widget(btns)

        self.note_dialog = MDDialog(title='Ajouter une note', type='custom', content_cls=content, size_hint=(0.92, None), radius=[18, 18, 18, 18], buttons=[])
        self._fit_dialog(self.note_dialog)
        self.note_dialog.open()
        Clock.schedule_once(lambda dt: setattr(note_field, 'focus', True), 0.25)

    def submit_simple_payment(self, x):
        now = time.time()
        if now - self._last_click_time < 1.0 or self.is_transaction_in_progress:
            return
        self._last_click_time = now
        self.is_transaction_in_progress = True

        amt_dec = FinancialEngine.quantize_money(self.txt_simple_amount.get_value())
        if amt_dec == 0 or abs(amt_dec) >= MAX_AMOUNT_LIMIT:
            self.is_transaction_in_progress = False
            self.notify('Montant invalide ou hors limites.', 'error')
            return

        if getattr(self, 'simple_pay_dialog', None):
            self.simple_pay_dialog.dismiss()

        base_type = 'client_pay' if self.current_mode in ('client_payment', 'client_pay') else 'supplier_pay'
        if base_type == 'supplier_pay':
            custom_note = 'Règlement' if amt_dec >= 0 else 'Crédit'
        else:
            custom_note = 'Versement' if amt_dec >= 0 else 'Crédit'

        server_id_to_update = None
        if self.editing_transaction_key == 'SERVER_EDIT_MODE':
            server_id_to_update = self.current_editing_server_id
        elif self.editing_transaction_key and self.offline_store.exists(self.editing_transaction_key):
            old_item = self.offline_store.get(self.editing_transaction_key)
            if old_item.get('synced') and old_item.get('order_data', {}).get('server_id'):
                server_id_to_update = old_item['order_data']['server_id']

        final_ts = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        if server_id_to_update and self.current_editing_date:
            final_ts = str(self.current_editing_date).split('.')[0]

        note_to_send = self.temp_note if getattr(self, 'temp_note', '') else self.current_user_name
        self.temp_note = ''
        data = {
            'entity_id': self.selected_entity['id'],
            'entity_name': self.selected_entity.get('name', ''),
            'amount': float(amt_dec),
            'type': base_type,
            'custom_label': custom_note,
            'user_name': self.current_user_name,
            'note': note_to_send,
            'is_simple_payment': True,
            'timestamp': final_ts,
            'server_id': server_id_to_update,
        }
        self.current_editing_server_id = None
        self.current_editing_date = None

        def _finish():
            self.is_transaction_in_progress = False

        def _offline_fallback():
            self.save_to_history(data, synced=False)
            self.update_local_entity_balance(data['entity_id'], -float(amt_dec))
            if getattr(self, 'mgmt_dialog', None) and self.mgmt_dialog.parent:
                self.populate_entity_manager_list(self.all_clients if base_type == 'client_pay' else self.all_suppliers)
            self.notify('Enregistré localement (hors ligne).', 'warning')
            _finish()

        if self.is_server_reachable:
            def _on_ok(req, res):
                if isinstance(res, dict) and res.get('status') == 'error':
                    self.is_transaction_in_progress = False
                    self.show_server_error_dialog('Opération refusée', ServerProtocol.translate_server_error_fr(res.get('message', '')))
                    return
                if isinstance(res, dict):
                    if res.get('server_id'):
                        data['server_id'] = res['server_id']
                    if res.get('invoice_number'):
                        data['invoice_number'] = res['invoice_number']
                self.save_to_history(data, synced=True)
                self.notify('Modifié avec succès' if server_id_to_update else 'Enregistré avec succès', 'success')
                self.fetch_entities('account' if base_type == 'client_pay' else 'supplier')
                self.fetch_admin_stats(show_notification=False)
                _finish()

            def _on_fail(req, err):
                is_biz, msg = ApiClient.extract_error_message(req, err)
                if is_biz:
                    self.is_transaction_in_progress = False
                    self.show_server_error_dialog('Opération refusée', msg)
                else:
                    _offline_fallback()

            UrlRequest(
                f'{self.api_base}/api/submit_payment',
                req_body=json.dumps(data),
                method='POST',
                on_success=_on_ok,
                on_failure=_on_fail,
                on_error=lambda r, e: _offline_fallback(),
            )
        else:
            _offline_fallback()

    def open_entity_history_dialog(self, entity: dict):
        self.history_target_entity = entity
        self.current_eh_filter = 'ALL'
        content = MDBoxLayout(orientation='vertical', size_hint_y=None, height=min(dp(605), Window.height * 0.82), spacing=dp(10), padding=[0, dp(2), 0, 0])
        filter_card = MDCard(orientation='vertical', size_hint=(1, None), adaptive_height=True, radius=[12], elevation=0, md_bg_color=(0.96, 0.97, 0.99, 1), line_color=(0.88, 0.9, 0.94, 1), line_width=1, padding=dp(8), spacing=dp(8))

        tabs_container, self.eh_period_btns = self._ui_period_tabs(self.filter_entity_history_list, self.open_entity_history_date_picker)
        filter_card.add_widget(tabs_container)

        self.btn_eh_filter = MDCard(orientation='horizontal', size_hint=(1, None), height=dp(38), radius=[10], elevation=0, md_bg_color=(0.22, 0.24, 0.28, 1), ripple_behavior=True, padding=[dp(12), 0], spacing=dp(8), on_release=self.open_entity_history_filter_menu)
        self.btn_eh_filter.add_widget(MDIcon(icon='filter-variant', theme_text_color='Custom', text_color=(1, 1, 1, 1), font_size='18sp', size_hint_x=None, width=dp(20), pos_hint={'center_y': 0.5}))
        self.lbl_eh_filter = MDLabel(text='FILTRER PAR TYPE', halign='center', valign='middle', bold=True, font_size='12.5sp', max_lines=1, shorten=True, theme_text_color='Custom', text_color=(1, 1, 1, 1))
        self.btn_eh_filter.add_widget(self.lbl_eh_filter)
        self.btn_eh_filter.add_widget(MDIcon(icon='chevron-down', theme_text_color='Custom', text_color=(1, 1, 1, 1), font_size='20sp', size_hint_x=None, width=dp(20), pos_hint={'center_y': 0.5}))
        filter_card.add_widget(self.btn_eh_filter)

        self.lbl_eh_period = MDLabel(text='', halign='center', font_style='Caption', bold=True, theme_text_color='Secondary', size_hint_y=None, height=dp(18))
        filter_card.add_widget(self.lbl_eh_period)
        content.add_widget(filter_card)

        self.rv_entity_history = HistoryRecycleView()
        self.rv_entity_history.size_hint_y = 1
        content.add_widget(self.rv_entity_history)
        content.add_widget(self._ui_card_btn('FERMER', (0.92, 0.93, 0.95, 1), text_color=(0.35, 0.35, 0.4, 1), height=46, on_release=lambda *a: self.entity_hist_dialog.dismiss() if getattr(self, 'entity_hist_dialog', None) else None))

        self.entity_hist_dialog = MDDialog(
            title=self.fix_text(f"Historique : {entity['name']}"),
            type='custom',
            content_cls=content,
            size_hint=(0.96, None),
            radius=[18, 18, 18, 18],
            buttons=[],
        )
        self._fit_dialog(self.entity_hist_dialog)
        self.entity_hist_dialog.open()
        self.filter_entity_history_list('auj')

    def open_entity_history_date_picker(self, instance):
        dp_dlg = MDDatePicker(mode='range')
        dp_dlg.bind(on_save=lambda inst, val, dr: self.filter_entity_history_list('custom', dr[0], dr[-1]) if dr else self.filter_entity_history_list('custom', val, val))
        dp_dlg.open()

    def open_entity_history_filter_menu(self, instance):
        is_supplier = self.current_entity_type_mgmt == 'supplier'
        if is_supplier:
            filters = [
                ('Tout', 'ALL'),
                ("Bon d'Achat (BA)", DOC_BA),
                ('Bon Initial (BI)', DOC_BI),
                ('Règlement Fourn.', 'PAY_SUPP'),
            ]
        else:
            filters = [
                ('Tout', 'ALL'),
                ('Bon de Table (BT)', DOC_BT),
                ('Vente Rapide (BV)', DOC_BV),
                ('Bon Initial (BI)', DOC_BI),
                ('Versement Client', 'PAY_CLIENT'),
            ]
        cur_code = getattr(self, 'current_eh_filter', 'ALL')
        options = [
            {
                'label': label,
                'code': code,
                'icon': 'filter-check' if code == 'ALL' else ('cash-plus' if code.startswith('PAY_') else DOC_VISUALS.get(code, {}).get('icon', 'file')),
                'color': (0.1, 0.45, 0.85, 1) if code == 'ALL' else ((0, 0.65, 0.25, 1) if code == 'PAY_CLIENT' else ((0.85, 0.42, 0, 1) if code == 'PAY_SUPP' else DOC_VISUALS.get(code, {}).get('color', (0.4, 0.45, 0.5, 1)))),
            }
            for label, code in filters
        ]
        self.hist_filter_dialog = self._ui_filter_menu('Filtrer par type', options, cur_code, self._apply_entity_history_filter)

    def _apply_entity_history_filter(self, code: str):
        self.current_eh_filter = code
        if getattr(self, 'btn_eh_filter', None) and getattr(self, 'lbl_eh_filter', None):
            if code == 'ALL':
                self.btn_eh_filter.md_bg_color = (0.22, 0.24, 0.28, 1)
                self.lbl_eh_filter.text = 'FILTRER PAR TYPE'
            else:
                self.btn_eh_filter.md_bg_color = (0, 0.55, 0.8, 1)
                self.lbl_eh_filter.text = f'FILTRE : {code}'
        s_d = getattr(self, '_eh_start_d', datetime.now().date())
        e_d = getattr(self, '_eh_end_d', datetime.now().date())
        self._process_entity_history_data(s_d, e_d)

    def filter_entity_history_list(self, filter_type=None, specific_date=None, specific_end_date=None):
        if not hasattr(self, 'rv_entity_history'):
            return
        today = datetime.now().date()
        start_d, end_d = today, today
        cal_lbl = 'CAL'
        active_k = filter_type or 'auj'

        if filter_type == 'custom' and specific_date:
            start_d, end_d = specific_date, (specific_end_date or specific_date)
            cal_lbl = start_d.strftime('%d/%m') if start_d == end_d else 'CAL'
        elif filter_type == 'hier':
            start_d = end_d = today - timedelta(days=1)
        elif filter_type == 'semaine':
            start_d = today - timedelta(days=(today.weekday() + 2) % 7)
        elif filter_type == 'mois':
            start_d = today.replace(day=1)
        else:
            active_k = 'auj'

        if getattr(self, 'eh_period_btns', None):
            self._activate_period_tab(self.eh_period_btns, active_k, cal_lbl)

        self._eh_start_d = start_d
        self._eh_end_d = end_d
        if getattr(self, 'lbl_eh_period', None):
            self.lbl_eh_period.text = f"Date : {start_d.strftime('%d/%m/%Y')}" if start_d == end_d else f"Du {start_d.strftime('%d/%m/%Y')} au {end_d.strftime('%d/%m/%Y')}"

        self.rv_entity_history.data = [{
            'type_str': 'Chargement...', 'ref_str': '', 'entity_str': 'Veuillez patienter',
            'date_str': '', 'amount_text': '', 'icon': 'timer-sand',
            'icon_color': [0.5, 0.5, 0.5, 1], 'bg_color': [1, 1, 1, 1],
            'is_local': False, 'raw_data': None,
        }]
        Clock.schedule_once(lambda dt: self._process_entity_history_data(start_d, end_d), 0.05)

    def _process_entity_history_data(self, start_date, end_date):
        if not self.is_server_reachable:
            self._eh_seq = getattr(self, '_eh_seq', 0) + 1
            self.eh_list_source = []
            self.eh_page_offset = 0
            self.is_loading_more_eh = False
            if getattr(self, 'rv_entity_history', None):
                self.rv_entity_history.loading_lock = False
                self._preserve_rv_scroll_on_append(
                    self.rv_entity_history,
                    [{
                        'type_str': 'Hors Ligne', 'ref_str': '', 'entity_str': 'Historique indisponible hors ligne',
                        'date_str': '', 'amount_text': '', 'icon': 'wifi-off',
                        'icon_color': [0.5, 0.5, 0.5, 1], 'bg_color': [1, 1, 1, 1],
                        'is_local': False, 'raw_data': None,
                    }],
                    reset=True,
                )
            return

        self._eh_seq = getattr(self, '_eh_seq', 0) + 1
        seq = self._eh_seq
        self.eh_list_source = []
        self.eh_page_offset = 0
        self.is_loading_more_eh = False
        if getattr(self, 'rv_entity_history', None):
            self.rv_entity_history.loading_lock = False

        target_entity = dict(getattr(self, 'history_target_entity', {}) or {})
        eh_filter = getattr(self, 'current_eh_filter', 'ALL')
        is_supplier_mgmt = self.current_entity_type_mgmt == 'supplier'

        def _worker():
            history_rows, open_trans_ids, ok = self._fetch_history_and_open_tables_sync(start_date, end_date)
            if seq != getattr(self, '_eh_seq', 0):
                return
            if not ok:
                def _on_fail(dt):
                    if seq != getattr(self, '_eh_seq', 0):
                        return
                    if getattr(self, 'rv_entity_history', None):
                        self._preserve_rv_scroll_on_append(
                            self.rv_entity_history,
                            [{
                                'type_str': 'Erreur', 'ref_str': '', 'entity_str': 'Erreur de connexion serveur.',
                                'date_str': '', 'amount_text': '', 'icon': 'wifi-off',
                                'icon_color': [0.8, 0, 0, 1], 'bg_color': [1, 1, 1, 1],
                                'is_local': False, 'raw_data': None,
                            }],
                            reset=True,
                        )

                Clock.schedule_once(_on_fail, 0)
                return
            self._prepare_entity_history_worker(
                history_rows or [],
                open_trans_ids or set(),
                target_entity,
                eh_filter,
                is_supplier_mgmt,
                seq,
            )

        threading.Thread(target=_worker, daemon=True).start()

    def _prepare_entity_history_worker(self, result: list, open_trans_ids: set, target_entity: dict, eh_filter: str, is_supplier_mgmt: bool, seq: int):
        target_id = str(target_entity.get('id', '')).strip()
        target_name = str(target_entity.get('name', '')).strip().lower()
        main_prefixes = (DOC_BT, DOC_BV, DOC_BA, DOC_BI)
        filtered_entries = []

        for item in result:
            if seq != getattr(self, '_eh_seq', 0):
                return
            if self._is_open_table_history_item(item, open_trans_ids):
                continue
            item_eid = item.get('entity_id')
            if item_eid is not None and target_id:
                if str(item_eid).strip() != target_id:
                    continue
            elif str(item.get('entity', '')).strip().lower() != target_name:
                continue
            desc = str(item.get('desc', '')).strip()
            desc_low = desc.lower()
            prefix = desc[:2].upper() if len(desc) >= 2 else ''
            is_main_doc = prefix in main_prefixes
            is_excess = any(k in desc_low for k in ('excédent', 'excedent', 'فائض'))
            is_linked_doc_payment = (
                not is_main_doc
                and not is_excess
                and (
                    'دفعة من' in desc
                    or 'payment from' in desc_low
                    or bool(re.search(r'\b(?:BT|BV|BA|BI)[-\s#]*\d+', desc, re.IGNORECASE))
                )
            )
            if is_linked_doc_payment:
                continue

            if eh_filter != 'ALL':
                if eh_filter in ('PAY_CLIENT', 'PAY_SUPP'):
                    if is_main_doc:
                        continue
                elif prefix != eh_filter:
                    continue

            filtered_entries.append({
                '_server_raw': item,
                '_is_supplier_mgmt': is_supplier_mgmt,
            })

        if not filtered_entries:
            filtered_entries.append({
                '_preformatted': {
                    'type_str': 'Information', 'ref_str': '', 'entity_str': 'Aucune transaction trouvée.',
                    'date_str': '', 'amount_text': '', 'icon': 'filter-outline',
                    'icon_color': [0.5, 0.5, 0.5, 1], 'bg_color': [1, 1, 1, 1],
                    'is_local': False, 'raw_data': None,
                }
            })

        self._apply_entity_history_source(filtered_entries, seq)

    @mainthread
    def _apply_entity_history_source(self, source_entries: list, seq: int):
        if seq != getattr(self, '_eh_seq', 0):
            return
        if not getattr(self, 'entity_hist_dialog', None) or not self.entity_hist_dialog.parent:
            return
        self.eh_list_source = source_entries
        self.eh_page_offset = 0
        self.is_loading_more_eh = False
        if getattr(self, 'rv_entity_history', None):
            self.rv_entity_history.loading_lock = False
            self.rv_entity_history.refresh_from_data()
        self.load_more_entity_history(reset=True)

    def load_more_entity_history(self, reset: bool = False):
        if getattr(self, 'is_loading_more_eh', False) and not reset:
            return
        if reset:
            self.eh_page_offset = 0
            self.is_loading_more_eh = False
            if getattr(self, 'rv_entity_history', None):
                self.rv_entity_history.loading_lock = False
                self.rv_entity_history.scroll_y = 1.0
                self.rv_entity_history.data = []

        src = getattr(self, 'eh_list_source', [])
        total_items = len(src)
        if self.eh_page_offset >= total_items:
            self.is_loading_more_eh = False
            if getattr(self, 'rv_entity_history', None):
                self.rv_entity_history.loading_lock = False
            return

        self.is_loading_more_eh = True
        start = self.eh_page_offset
        end = min(start + 50, total_items)
        batch = src[start:end]
        seq = getattr(self, '_eh_seq', 0)
        threading.Thread(
            target=self._process_entity_history_batch,
            args=(batch, reset, len(batch), seq),
            daemon=True,
        ).start()

    def _process_entity_history_batch(self, batch: list, reset: bool, batch_len: int, seq: int):
        main_prefixes = (DOC_BT, DOC_BV, DOC_BA, DOC_BI)
        rv_data = []
        for entry in batch:
            try:
                if '_preformatted' in entry:
                    rv_data.append(entry['_preformatted'])
                    continue
                item = entry['_server_raw']
                is_supplier_mgmt = entry.get('_is_supplier_mgmt', False)
                desc = str(item.get('desc', '')).strip()
                desc_low = desc.lower()
                prefix = desc[:2].upper() if len(desc) >= 2 else ''
                amount = FinancialEngine.to_decimal(item.get('amount', 0))
                is_main_doc = prefix in main_prefixes
                is_excess = any(k in desc_low for k in ('excédent', 'excedent', 'فائض'))

                vis = DOC_VISUALS.get(prefix, {'icon': 'file-document', 'color': (0.2, 0.2, 0.2, 1), 'bg': (0.98, 0.98, 0.99, 1)})
                icon, color, bg_c = vis['icon'], vis['color'], vis['bg']
                amount_text = FinancialEngine.format_money(abs(amount))
                final_desc = desc
                type_str = DOC_LABELS_FR.get(prefix, 'Opération')

                if not is_main_doc:
                    if amount < 0:
                        is_supp = is_supplier_mgmt or any(k in desc_low for k in ('règlement', 'reglement', 'supplier', 'سداد'))
                        icon = 'cash-refund' if is_supp else 'cash-plus'
                        color = (0.88, 0.45, 0, 1) if is_supp else (0.04, 0.62, 0.25, 1)
                        bg_c = (1, 0.95, 0.9, 1) if is_supp else (0.93, 1, 0.94, 1)
                        type_str = 'Règlement' if is_supp else 'Versement'
                        amount_text = f'+ {FinancialEngine.format_money(abs(amount))}'
                        final_desc = 'Versement (Excédent)' if is_excess else (desc if desc else f"{type_str} ({item.get('user', '')})")
                    else:
                        icon, color, bg_c = 'notebook-edit', (0.82, 0.12, 0.12, 1), (1, 0.94, 0.94, 1)
                        type_str = 'Crédit / Dette'
                        amount_text = f'- {FinancialEngine.format_money(abs(amount))}'
                        final_desc = desc if ('crédit' in desc_low or 'dette' in desc_low) else f'Crédit ({desc})'

                rv_data.append({
                    'type_str': type_str,
                    'ref_str': f"{item.get('time', '')} • {item.get('user', '')}",
                    'entity_str': final_desc,
                    'date_str': '',
                    'amount_text': amount_text,
                    'icon': icon,
                    'icon_color': color,
                    'bg_color': bg_c,
                    'is_local': False,
                    'raw_data': item,
                    'key': '',
                })
            except Exception:
                continue
        self._append_entity_history_to_rv(rv_data, reset, batch_len, seq)

    @mainthread
    def _append_entity_history_to_rv(self, new_data: list, reset: bool, consumed_len: int, seq: int):
        if seq != getattr(self, '_eh_seq', 0):
            return
        if not getattr(self, 'rv_entity_history', None) or not getattr(self, 'entity_hist_dialog', None) or not self.entity_hist_dialog.parent:
            self.is_loading_more_eh = False
            return
        if reset:
            self.eh_page_offset = consumed_len
        else:
            self.eh_page_offset += consumed_len
        self._preserve_rv_scroll_on_append(self.rv_entity_history, new_data, reset)
        self.is_loading_more_eh = False

    def save_to_history(self, data: dict, synced: bool = False):
        if not synced:
            self.notify('Sauvegarde locale...', 'warning')
        key_name = None
        if self.editing_transaction_key and self.editing_transaction_key != 'SERVER_EDIT_MODE':
            key_name = self.editing_transaction_key
            if self.offline_store.exists(key_name):
                old_data = self.offline_store.get(key_name).get('order_data', {})
                if old_data.get('is_simple_payment') and old_data.get('entity_id'):
                    self.update_local_entity_balance(old_data['entity_id'], float(old_data.get('amount', 0)))
        if not key_name:
            ts_sec = int(time.time())
            uid = random.randint(1000, 9999)
            suffix = 'PAY' if data.get('is_simple_payment') else data.get('doc_type', DOC_BV)
            key_name = f'{ts_sec}_{uid}_{suffix}'

        self.offline_store.put(key_name, order_data=data, synced=synced, sync_timestamp=time.time() if synced else 0)
        self.editing_transaction_key = None
        if not synced:
            self._reset_notification_state(0)
            if getattr(self, 'pending_dialog', None) and self.pending_dialog.parent:
                self.refresh_history_list()

    def show_pending_dialog(self):
        if not self.is_admin_mode:
            return
        self.current_history_filter = 'ALL'
        content = MDBoxLayout(orientation='vertical', spacing=dp(10), size_hint_y=None, height=min(dp(605), Window.height * 0.82), padding=[0, dp(2), 0, 0])
        filter_card = MDCard(orientation='vertical', size_hint=(1, None), adaptive_height=True, radius=[12], elevation=0, md_bg_color=(0.96, 0.97, 0.99, 1), line_color=(0.88, 0.9, 0.94, 1), line_width=1, padding=dp(8), spacing=dp(8))

        tabs_container, self.hist_period_btns = self._ui_period_tabs(self.filter_history_list, self.open_history_date_picker)
        filter_card.add_widget(tabs_container)

        self.btn_hist_filter = MDCard(orientation='horizontal', size_hint=(1, None), height=dp(38), radius=[10], elevation=0, md_bg_color=(0.22, 0.24, 0.28, 1), ripple_behavior=True, padding=[dp(12), 0], spacing=dp(8), on_release=self.open_history_filter_menu)
        self.btn_hist_filter.add_widget(MDIcon(icon='filter-variant', theme_text_color='Custom', text_color=(1, 1, 1, 1), font_size='18sp', size_hint_x=None, width=dp(20), pos_hint={'center_y': 0.5}))
        self.lbl_hist_filter = MDLabel(text='FILTRER PAR TYPE', halign='center', valign='middle', bold=True, font_size='12.5sp', max_lines=1, shorten=True, theme_text_color='Custom', text_color=(1, 1, 1, 1))
        self.btn_hist_filter.add_widget(self.lbl_hist_filter)
        self.btn_hist_filter.add_widget(MDIcon(icon='chevron-down', theme_text_color='Custom', text_color=(1, 1, 1, 1), font_size='20sp', size_hint_x=None, width=dp(20), pos_hint={'center_y': 0.5}))
        filter_card.add_widget(self.btn_hist_filter)

        self.lbl_hist_period = MDLabel(text='', halign='center', font_style='Caption', bold=True, theme_text_color='Secondary', size_hint_y=None, height=dp(18))
        filter_card.add_widget(self.lbl_hist_period)
        content.add_widget(filter_card)

        self.rv_history = HistoryRecycleView()
        self.rv_history.size_hint_y = 1
        content.add_widget(self.rv_history)
        content.add_widget(self._ui_card_btn('FERMER', (0.92, 0.93, 0.95, 1), text_color=(0.35, 0.35, 0.4, 1), height=46, on_release=lambda *a: self.pending_dialog.dismiss() if getattr(self, 'pending_dialog', None) else None))

        self.pending_dialog = MDDialog(
            title='Historique des Opérations',
            type='custom',
            content_cls=content,
            size_hint=(0.96, None),
            radius=[18, 18, 18, 18],
            buttons=[],
        )
        self._fit_dialog(self.pending_dialog)
        self.pending_dialog.open()
        self.filter_history_list('auj')

    def open_history_filter_menu(self, instance):
        filters = [
            ('Tout', 'ALL'),
            ('Bon de Table (BT)', DOC_BT),
            ('Vente Rapide (BV)', DOC_BV),
            ("Bon d'Achat (BA)", DOC_BA),
            ('Bon Initial (BI)', DOC_BI),
            ('Versement', 'VERSEMENT'),
            ('Règlement', 'REGLEMENT'),
            ('Crédit / Dette', 'CREDIT'),
        ]
        special_styles = {
            'ALL': ('filter-check', (0.1, 0.45, 0.85, 1)),
            'VERSEMENT': ('cash-plus', (0.04, 0.62, 0.25, 1)),
            'REGLEMENT': ('cash-refund', (0.88, 0.45, 0, 1)),
            'CREDIT': ('notebook-edit', (0.82, 0.12, 0.12, 1)),
        }
        cur_code = getattr(self, 'current_history_filter', 'ALL')
        options = [
            {
                'label': label,
                'code': code,
                'icon': special_styles[code][0] if code in special_styles else DOC_VISUALS.get(code, {}).get('icon', 'file'),
                'color': special_styles[code][1] if code in special_styles else DOC_VISUALS.get(code, {}).get('color', (0.4, 0.45, 0.5, 1)),
            }
            for label, code in filters
        ]
        self.hist_filter_dialog = self._ui_filter_menu('Filtrer par type', options, cur_code, self.set_history_filter)

    def set_history_filter(self, filter_type: str):
        self.current_history_filter = filter_type
        filter_labels = {
            'VERSEMENT': 'Versement',
            'REGLEMENT': 'Règlement',
            'CREDIT': 'Crédit / Dette',
        }
        disp_lbl = filter_labels.get(filter_type, filter_type)
        if getattr(self, 'btn_hist_filter', None) and getattr(self, 'lbl_hist_filter', None):
            if filter_type == 'ALL':
                self.btn_hist_filter.md_bg_color = (0.22, 0.24, 0.28, 1)
                self.lbl_hist_filter.text = 'FILTRER PAR TYPE'
            else:
                self.btn_hist_filter.md_bg_color = (0, 0.55, 0.8, 1)
                self.lbl_hist_filter.text = f'FILTRE : {disp_lbl}'
        self.notify(f'Filtre actif : {disp_lbl}', 'info')
        self.refresh_history_list()

    def open_history_date_picker(self, instance):
        dp_dlg = MDDatePicker(mode='range')
        dp_dlg.bind(on_save=lambda inst, val, dr: self.filter_history_list('custom', dr[0], dr[-1]) if dr else self.filter_history_list('custom', val, val))
        dp_dlg.open()

    def refresh_history_list(self):
        today = datetime.now().date()
        start_d = getattr(self, 'history_view_start', today)
        end_d = getattr(self, 'history_view_end', today)
        Clock.schedule_once(lambda dt: self._process_history_data(start_d, end_d), 0.05)

    def filter_history_list(self, filter_type=None, specific_date=None, specific_end_date=None):
        if not getattr(self, 'hist_period_btns', None):
            if specific_date:
                self.history_view_start = specific_date
                self.history_view_end = specific_end_date or specific_date
            return

        today = datetime.now().date()
        start_d, end_d = today, today
        cal_lbl = 'CAL'
        active_k = filter_type or 'auj'

        if filter_type == 'custom' and specific_date:
            start_d, end_d = specific_date, (specific_end_date or specific_date)
            cal_lbl = start_d.strftime('%d/%m') if start_d == end_d else 'CAL'
        elif filter_type == 'hier':
            start_d = end_d = today - timedelta(days=1)
        elif filter_type == 'semaine':
            start_d = today - timedelta(days=(today.weekday() + 2) % 7)
        elif filter_type == 'mois':
            start_d = today.replace(day=1)
        else:
            active_k = 'auj'

        self._activate_period_tab(self.hist_period_btns, active_k, cal_lbl)
        self.history_view_start = start_d
        self.history_view_end = end_d
        if getattr(self, 'lbl_hist_period', None):
            self.lbl_hist_period.text = f"Date : {start_d.strftime('%d/%m/%Y')}" if start_d == end_d else f"Du {start_d.strftime('%d/%m/%Y')} au {end_d.strftime('%d/%m/%Y')}"
        self.refresh_history_list()

    @staticmethod
    def _is_open_table_history_item(item: dict, open_trans_ids: set) -> bool:
        if not isinstance(item, dict):
            return False
        if item.get('is_open') is True or item.get('table_open') is True:
            return True
        if item.get('is_closed') is False or item.get('closed') is False:
            return True
        st = str(item.get('status', '') or '').strip().lower()
        if st in ('open', 'occupied', 'pending', 'active', 'in_progress', 'unpaid_table'):
            return True
        item_id = str(item.get('id', '') or '').strip()
        if item_id and item_id in open_trans_ids:
            return True
        return False

    def _fetch_history_and_open_tables_sync(self, start_date, end_date) -> tuple:
        headers = ApiClient.build_headers()
        base = self.api_base
        history_rows = []
        open_trans_ids = set()
        history_ok = False

        def _get_history():
            nonlocal history_rows, history_ok
            r = requests.get(
                f'{base}/api/history?start_date={start_date}&end_date={end_date}',
                headers=headers,
                timeout=12,
                verify=False,
            )
            if r.status_code == 200:
                data = r.json()
                history_rows = data if isinstance(data, list) else []
                history_ok = True

        def _get_open_table_ids():
            try:
                rt = requests.get(f'{base}/api/tables', headers=headers, timeout=8, verify=False)
                if rt.status_code != 200:
                    return
                tables = rt.json()
                if not isinstance(tables, list):
                    return
                occupied_tids = [
                    t.get('id') for t in tables
                    if isinstance(t, dict) and (t.get('status') == 'occupied' or t.get('occupied_seats'))
                ]
                if not occupied_tids:
                    return

                def _fetch_seats(tid):
                    try:
                        rs = requests.get(f'{base}/api/table_seats/{tid}', headers=headers, timeout=6, verify=False)
                        if rs.status_code == 200:
                            seats = rs.json()
                            if isinstance(seats, dict):
                                return [
                                    str(v.get('trans_id')).strip()
                                    for v in seats.values()
                                    if isinstance(v, dict) and v.get('trans_id') is not None
                                ]
                    except Exception:
                        pass
                    return []

                with concurrent.futures.ThreadPoolExecutor(max_workers=min(6, len(occupied_tids))) as ex:
                    for ids_list in ex.map(_fetch_seats, occupied_tids):
                        for tid_str in ids_list:
                            if tid_str:
                                open_trans_ids.add(tid_str)
            except Exception:
                pass

        try:
            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                f_hist = pool.submit(_get_history)
                f_open = pool.submit(_get_open_table_ids)
                f_hist.result()
                f_open.result()
        except Exception:
            history_ok = False

        return history_rows, open_trans_ids, history_ok

    def _process_history_data(self, start_date, end_date):
        self._history_seq = getattr(self, '_history_seq', 0) + 1
        seq = self._history_seq
        self.history_list_source = []
        self.history_page_offset = 0
        self.is_loading_more_history = False
        if getattr(self, 'rv_history', None):
            self.rv_history.loading_lock = False

        local_rows = []
        local_items = []
        for k in list(self.offline_store.keys()):
            try:
                item_store = self.offline_store.get(k)
                if item_store.get('synced', False):
                    continue
                data = item_store.get('order_data', {})
                doc_type = data.get('doc_type', DOC_BV)
                if doc_type == DOC_BT and k.startswith('offline_'):
                    continue
                is_simple = data.get('is_simple_payment', False)
                is_expense = data.get('is_expense', False)
                if is_simple:
                    amt_loc = FinancialEngine.to_decimal(data.get('amount', 0))
                    if amt_loc >= 0:
                        is_supp = data.get('type', 'client_pay') == 'supplier_pay' or 'règlement' in str(data.get('custom_label', '')).lower()
                        local_filter_code = 'REGLEMENT' if is_supp else 'VERSEMENT'
                    else:
                        local_filter_code = 'CREDIT'
                elif is_expense:
                    local_filter_code = 'EXPENSE'
                else:
                    local_filter_code = doc_type
                if self.current_history_filter != 'ALL' and local_filter_code != self.current_history_filter:
                    continue

                ts_val = None
                if k.startswith('offline_vr_'):
                    parts = k.split('_')
                    if len(parts) >= 3 and parts[2].isdigit():
                        ts_val = int(int(parts[2]) / 1000)
                else:
                    parts = k.split('_')
                    if parts[0].isdigit():
                        ts_val = int(parts[0])

                if ts_val is not None:
                    item_date = datetime.fromtimestamp(ts_val).date()
                    if start_date <= item_date <= end_date:
                        local_items.append((ts_val, k, item_store))
            except Exception:
                continue

        local_items.sort(key=lambda x: x[0], reverse=True)
        for ts_val, k, item_store in local_items:
            data = item_store['order_data']
            doc_type = data.get('doc_type', DOC_BV)
            is_simple = data.get('is_simple_payment', False)
            is_expense = data.get('is_expense', False)
            sync_err = item_store.get('sync_error', '')
            dt_str = datetime.fromtimestamp(ts_val).strftime('%H:%M')

            ent_id = data.get('entity_id')
            entity_name = 'COMPTOIR'
            if is_expense:
                entity_name = data.get('category', 'Dépense')
            elif ent_id:
                found = next((c for c in self.all_clients if c['id'] == ent_id), None) or next((s for s in self.all_suppliers if s['id'] == ent_id), None)
                entity_name = found.get('name', 'Tiers') if found else 'Tiers'

            if is_simple or is_expense:
                amount = FinancialEngine.to_decimal(data.get('amount', 0))
            else:
                amount = FinancialEngine.calculate_cart_totals(data.get('items', []))

            full_doc_name = 'Dépense (Local)' if is_expense else DOC_LABELS_FR.get(doc_type, doc_type)
            vis = DOC_VISUALS.get(doc_type, {'icon': 'file-document', 'color': (0, 0.5, 0.8, 1), 'bg': (1, 1, 1, 1)})
            icon_name, icon_color, bg_col = vis['icon'], vis['color'], vis['bg']
            amount_text = FinancialEngine.format_money(abs(amount))

            if sync_err:
                bg_col, icon_name, icon_color = (1, 0.88, 0.88, 1), 'alert-circle', (0.85, 0, 0, 1)
            elif is_expense:
                icon_name, icon_color, bg_col = 'cash-minus', (0.8, 0.1, 0.1, 1), (1, 0.94, 0.94, 1)
            elif is_simple:
                p_type = data.get('type', 'client_pay')
                if amount >= 0:
                    is_supp = p_type == 'supplier_pay' or 'règlement' in str(data.get('custom_label', '')).lower()
                    full_doc_name = 'Règlement' if is_supp else 'Versement'
                    icon_name = 'cash-refund' if is_supp else 'cash-plus'
                    icon_color = (0.88, 0.45, 0, 1) if is_supp else (0.04, 0.62, 0.25, 1)
                    bg_col = (1, 0.95, 0.9, 1) if is_supp else (0.93, 1, 0.94, 1)
                    amount_text = f'+ {FinancialEngine.format_money(abs(amount))}'
                else:
                    full_doc_name, icon_name, icon_color, bg_col = 'Crédit / Dette', 'notebook-edit', (0.82, 0.12, 0.12, 1), (1, 0.94, 0.94, 1)
                    amount_text = f'- {FinancialEngine.format_money(abs(amount))}'

            ref_prefix = 'Erreur Sync' if sync_err else 'Local'
            local_rows.append({
                'type_str': full_doc_name,
                'ref_str': f"{ref_prefix} • {data.get('user_name', self.current_user_name)}",
                'entity_str': sync_err if sync_err else entity_name,
                'date_str': dt_str,
                'amount_text': amount_text,
                'icon': icon_name,
                'icon_color': icon_color,
                'bg_color': bg_col,
                'is_local': True,
                'key': k,
                'raw_data': None,
            })

        self._history_local_rows = list(local_rows)

        if self.is_server_reachable:
            if local_rows:
                self.history_list_source = [{'_preformatted': r} for r in local_rows]
                self.load_more_history(reset=True)
            elif getattr(self, 'rv_history', None):
                self._preserve_rv_scroll_on_append(
                    self.rv_history,
                    [{
                        'type_str': 'Chargement...', 'ref_str': '', 'entity_str': 'Veuillez patienter',
                        'date_str': '', 'amount_text': '', 'icon': 'timer-sand',
                        'icon_color': [0.5, 0.5, 0.5, 1], 'bg_color': [1, 1, 1, 1],
                        'is_local': False, 'key': '', 'raw_data': None,
                    }],
                    reset=True,
                )
            hist_filter = self.current_history_filter

            def _worker():
                rows, open_ids, ok = self._fetch_history_and_open_tables_sync(start_date, end_date)
                if seq != getattr(self, '_history_seq', 0):
                    return
                if ok:
                    self._prepare_history_server_worker(
                        rows or [],
                        open_ids or set(),
                        list(local_rows),
                        hist_filter,
                        seq,
                    )
                else:
                    Clock.schedule_once(lambda dt: self._on_history_fail(None, 'Serveur inaccessible', seq=seq), 0)

            threading.Thread(target=_worker, daemon=True).start()
        else:
            entries = [{'_preformatted': r} for r in local_rows]
            if not entries:
                entries.append({
                    '_preformatted': {
                        'type_str': 'Information', 'ref_str': '', 'entity_str': 'Aucune opération trouvée.',
                        'date_str': '', 'amount_text': '', 'icon': 'information-outline',
                        'icon_color': [0.5, 0.5, 0.5, 1], 'bg_color': [1, 1, 1, 1],
                        'is_local': False, 'key': '', 'raw_data': None,
                    }
                })
            self.history_list_source = entries
            self.load_more_history(reset=True)

    def _prepare_history_server_worker(self, result: list, open_ids: set, local_rows: list, hist_filter: str, seq: int):
        main_prefixes = (DOC_BT, DOC_BV, DOC_BA, DOC_BI)
        entries = [{'_preformatted': r} for r in local_rows]

        for item in result:
            if seq != getattr(self, '_history_seq', 0):
                return
            if item.get('is_transfer', False):
                continue
            if self._is_open_table_history_item(item, open_ids):
                continue
            desc = str(item.get('desc', '')).strip()
            desc_low = desc.lower()
            prefix = desc[:2].upper() if len(desc) >= 2 else ''
            amount = FinancialEngine.to_decimal(item.get('amount', 0))

            is_main_doc = prefix in main_prefixes
            is_excess = any(k in desc_low for k in ('excédent', 'excedent', 'فائض'))
            if not is_main_doc and not is_excess and (
                'دفعة من' in desc
                or 'payment from' in desc_low
                or bool(re.search(r'\b(?:BT|BV|BA|BI)[-\s#]*\d+', desc, re.IGNORECASE))
            ):
                continue

            is_reg = any(k in desc_low for k in ('règlement', 'reglement', 'سداد', 'supplier'))
            if hist_filter != 'ALL':
                if hist_filter == 'VERSEMENT':
                    if is_main_doc or amount >= 0 or is_reg:
                        continue
                elif hist_filter == 'REGLEMENT':
                    if is_main_doc or amount >= 0 or not is_reg:
                        continue
                elif hist_filter == 'CREDIT':
                    if is_main_doc or amount < 0:
                        continue
                else:
                    if not is_main_doc or prefix != hist_filter:
                        continue

            entries.append({'_server_raw': item})

        if not entries:
            entries.append({
                '_preformatted': {
                    'type_str': 'Information', 'ref_str': '', 'entity_str': 'Aucune opération trouvée.',
                    'date_str': '', 'amount_text': '', 'icon': 'information-outline',
                    'icon_color': [0.5, 0.5, 0.5, 1], 'bg_color': [1, 1, 1, 1],
                    'is_local': False, 'key': '', 'raw_data': None,
                }
            })

        self._apply_history_source(entries, seq)

    @mainthread
    def _apply_history_source(self, source_entries: list, seq: int):
        if seq != getattr(self, '_history_seq', 0):
            return
        if not getattr(self, 'pending_dialog', None) or not self.pending_dialog.parent:
            return
        self.history_list_source = source_entries
        self.history_page_offset = 0
        self.is_loading_more_history = False
        if getattr(self, 'rv_history', None):
            self.rv_history.loading_lock = False
            self.rv_history.refresh_from_data()
        self.load_more_history(reset=True)

    def load_more_history(self, reset: bool = False):
        if getattr(self, 'is_loading_more_history', False) and not reset:
            return
        if reset:
            self.history_page_offset = 0
            self.is_loading_more_history = False
            if getattr(self, 'rv_history', None):
                self.rv_history.loading_lock = False
                self.rv_history.scroll_y = 1.0
                self.rv_history.data = []

        src = getattr(self, 'history_list_source', [])
        total_items = len(src)
        if self.history_page_offset >= total_items:
            self.is_loading_more_history = False
            if getattr(self, 'rv_history', None):
                self.rv_history.loading_lock = False
            return

        self.is_loading_more_history = True
        start = self.history_page_offset
        end = min(start + 50, total_items)
        batch = src[start:end]
        seq = getattr(self, '_history_seq', 0)
        threading.Thread(
            target=self._process_history_batch,
            args=(batch, reset, len(batch), seq),
            daemon=True,
        ).start()

    def _process_history_batch(self, batch: list, reset: bool, batch_len: int, seq: int):
        main_prefixes = (DOC_BT, DOC_BV, DOC_BA, DOC_BI)
        rv_data = []
        for entry in batch:
            try:
                if '_preformatted' in entry:
                    rv_data.append(entry['_preformatted'])
                    continue
                item = entry['_server_raw']
                desc = str(item.get('desc', '')).strip()
                desc_low = desc.lower()
                prefix = desc[:2].upper() if len(desc) >= 2 else ''
                amount = FinancialEngine.to_decimal(item.get('amount', 0))
                is_main_doc = prefix in main_prefixes
                is_reg = any(k in desc_low for k in ('règlement', 'reglement', 'سداد', 'supplier'))

                raw_ent = str(item.get('entity', ''))
                ent_disp = 'COMPTOIR' if ServerProtocol.is_default_entity_name(raw_ent) else raw_ent

                full_doc_name = DOC_LABELS_FR.get(prefix, desc)
                vis = DOC_VISUALS.get(prefix, {'icon': 'file-document', 'color': (0, 0.5, 0.8, 1), 'bg': (0.98, 0.99, 1, 1)})
                bg_col, icon_name, icon_color = vis['bg'], vis['icon'], vis['color']
                amount_text = FinancialEngine.format_money(abs(amount))

                if not is_main_doc:
                    if amount < 0:
                        full_doc_name = 'Règlement' if is_reg else 'Versement'
                        icon_name = 'cash-refund' if is_reg else 'cash-plus'
                        icon_color = (0.88, 0.45, 0, 1) if is_reg else (0.04, 0.62, 0.25, 1)
                        bg_col = (1, 0.95, 0.9, 1) if is_reg else (0.93, 1, 0.94, 1)
                        amount_text = f'+ {FinancialEngine.format_money(abs(amount))}'
                    else:
                        full_doc_name, icon_name, icon_color, bg_col = 'Crédit / Dette', 'notebook-edit', (0.82, 0.12, 0.12, 1), (1, 0.94, 0.94, 1)
                        amount_text = f'- {FinancialEngine.format_money(abs(amount))}'

                t_raw = str(item.get('time', ''))
                time_str = t_raw.split(' ')[1] if ' ' in t_raw else t_raw
                rv_data.append({
                    'type_str': full_doc_name,
                    'ref_str': f"{desc} • {item.get('user', '')}",
                    'entity_str': ent_disp,
                    'date_str': time_str,
                    'amount_text': amount_text,
                    'icon': icon_name,
                    'icon_color': icon_color,
                    'bg_color': bg_col,
                    'is_local': False,
                    'key': '',
                    'raw_data': item,
                })
            except Exception:
                continue
        self._append_history_to_rv(rv_data, reset, batch_len, seq)

    @mainthread
    def _append_history_to_rv(self, new_data: list, reset: bool, consumed_len: int, seq: int):
        if seq != getattr(self, '_history_seq', 0):
            return
        if not getattr(self, 'rv_history', None) or not getattr(self, 'pending_dialog', None) or not self.pending_dialog.parent:
            self.is_loading_more_history = False
            return
        if reset:
            self.history_page_offset = consumed_len
        else:
            self.history_page_offset += consumed_len
        self._preserve_rv_scroll_on_append(self.rv_history, new_data, reset)
        self.is_loading_more_history = False

    def _on_history_fail(self, req, err, seq=None):
        if seq is not None and seq != getattr(self, '_history_seq', 0):
            return
        entries = [{'_preformatted': r} for r in getattr(self, '_history_local_rows', [])]
        entries.append({
            '_preformatted': {
                'type_str': 'Erreur', 'ref_str': str(err), 'entity_str': 'Erreur de chargement serveur.',
                'date_str': '', 'amount_text': '', 'icon': 'alert-circle',
                'icon_color': [0.8, 0, 0, 1], 'bg_color': [1, 1, 1, 1],
                'is_local': False, 'key': '', 'raw_data': None,
            }
        })
        self.history_list_source = entries
        self.history_page_offset = 0
        self.is_loading_more_history = False
        self.load_more_history(reset=True)

    def handle_pending_item(self, key: str):
        from kivy.uix.recycleboxlayout import RecycleBoxLayout

        if not self.offline_store.exists(key):
            return
        item_data = self.offline_store.get(key)
        data = item_data.get('order_data', {})
        doc_type = data.get('doc_type', DOC_BV)
        sync_err = item_data.get('sync_error', '')

        if getattr(self, 'pending_dialog', None):
            self.pending_dialog.dismiss()

        if getattr(self, 'srv_dialog', None):
            try:
                self.srv_dialog.dismiss()
            except Exception:
                pass
            self.srv_dialog = None

        def _delete_local():
            if getattr(self, 'srv_dialog', None):
                self.srv_dialog.dismiss()
            self.offline_store.delete(key)
            self._reset_notification_state(0)
            self.notify('Opération locale supprimée.', 'info')
            self.show_pending_dialog()

        def _confirm_del(x):
            self.confirm_del_dialog = self._ui_confirm_dialog(
                title='Confirmation',
                message='Voulez-vous vraiment supprimer cette opération locale ?',
                confirm_text='OUI, SUPPRIMER',
                cancel_text='NON',
                icon='trash-can-outline',
                confirm_icon='trash-can-outline',
                on_confirm=_delete_local,
            )

        def _retry_sync(x):
            if getattr(self, 'srv_dialog', None):
                self.srv_dialog.dismiss()
            item_data.pop('sync_error', None)
            self.offline_store.put(key, **item_data)
            self.process_offline_queue(force=True)
            self.notify('Nouvelle tentative de synchronisation...', 'info')

        vis = DOC_VISUALS.get(doc_type, {'icon': 'file-document', 'color': (0.2, 0.3, 0.5, 1), 'bg': (0.96, 0.97, 0.99, 1)})
        content = MDBoxLayout(orientation='vertical', spacing=dp(10), size_hint_y=None, height=min(dp(580), Window.height * 0.84), padding=[0, 0, 0, 0])

        top_bar = MDBoxLayout(orientation='horizontal', size_hint=(1, None), height=dp(38), spacing=dp(8))
        top_bar.add_widget(MDLabel(text='Détails (Non synchronisé)', font_style='H6', bold=True, theme_text_color='Primary', valign='center'))
        top_bar.add_widget(self._ui_icon_pill('trash-can-outline', (1, 0.93, 0.93, 1), (0.82, 0.12, 0.12, 1), on_release=_confirm_del, border_color=(0.94, 0.74, 0.74, 1), size_dp=36, icon_size='19sp'))
        top_bar.add_widget(self._ui_icon_pill('close', (0.92, 0.93, 0.95, 1), (0.35, 0.35, 0.4, 1), on_release=lambda x: self.srv_dialog.dismiss(), size_dp=36, icon_size='19sp'))
        content.add_widget(top_bar)

        header_box = MDCard(orientation='vertical', adaptive_height=True, padding=dp(12), spacing=dp(6), md_bg_color=vis['bg'], line_color=(vis['color'][0], vis['color'][1], vis['color'][2], 0.25), line_width=1, radius=[14], elevation=0)
        header_box.add_widget(MDLabel(text=self.fix_text(DOC_LABELS_FR.get(doc_type, doc_type)), bold=True, font_style='Subtitle1', theme_text_color='Primary', adaptive_height=True))
        if sync_err:
            header_box.add_widget(self._ui_wrap_label(f'Erreur serveur : {sync_err}', font_style='Caption', bold=True, theme_color='Custom', text_color=(0.82, 0.12, 0.12, 1), min_h=18))
        content.add_widget(header_box)

        rv_rows = []
        raw_items = data.get('items', [])
        if raw_items:
            for item in raw_items:
                qty = FinancialEngine.to_decimal(item.get('qty', 0))
                price = FinancialEngine.to_decimal(item.get('price', 0))
                note_s = str(item.get('note', '') or '').strip()
                rv_rows.append({
                    'item_title': self.fix_text(item.get('name', '')),
                    'item_note': self.fix_text(f'Note : {note_s}') if note_s else '',
                    'item_sub': f'{FinancialEngine.format_qty(qty)} x {FinancialEngine.format_money(price)}',
                    'is_info': False,
                })
        else:
            rv_rows.append({
                'item_title': f"Montant : {FinancialEngine.format_money(data.get('amount', 0))}",
                'item_note': '',
                'item_sub': '',
                'is_info': True,
            })

        class _PendingDetailsItemRow(RecycleDataViewBehavior, MDCard):
            def __init__(self, **kwargs):
                super().__init__(**kwargs)
                self.orientation = 'vertical'
                self.size_hint_y = None
                self.height = dp(78)
                self.radius = [10]
                self.elevation = 0
                self.line_width = 1
                self.padding = [dp(10), dp(6), dp(10), dp(6)]
                self.spacing = dp(2)

                self.lbl_name = MDLabel(
                    text='',
                    font_name='ArabicFont',
                    font_size='14.5sp',
                    bold=True,
                    theme_text_color='Primary',
                    halign='left',
                    valign='center',
                    max_lines=2,
                    shorten=True,
                    shorten_from='right',
                    size_hint_y=1,
                )
                self.lbl_name.bind(size=lambda inst, val: setattr(inst, 'text_size', val))

                self.lbl_note = MDLabel(
                    text='',
                    font_name='ArabicFont',
                    font_size='11.5sp',
                    bold=True,
                    theme_text_color='Custom',
                    text_color=(0.6, 0.35, 0, 1),
                    halign='left',
                    valign='center',
                    max_lines=1,
                    shorten=True,
                    size_hint_y=None,
                    height=0,
                    opacity=0,
                )

                self.lbl_sub = MDLabel(
                    text='',
                    font_name='ArabicFont',
                    font_size='13sp',
                    bold=True,
                    theme_text_color='Secondary',
                    halign='left',
                    valign='center',
                    max_lines=1,
                    shorten=True,
                    size_hint_y=None,
                    height=dp(18),
                )

                self.add_widget(self.lbl_name)
                self.add_widget(self.lbl_note)
                self.add_widget(self.lbl_sub)

            def refresh_view_attrs(self, rv, index, data):
                self.index = index
                is_info = bool(data.get('is_info', False))
                sub_txt = data.get('item_sub', '')
                note_txt = data.get('item_note', '')

                self.lbl_name.text = data.get('item_title', '')
                self.lbl_name.halign = 'center' if (is_info and not sub_txt) else 'left'

                self.lbl_note.text = note_txt
                self.lbl_note.height = dp(15) if note_txt else 0
                self.lbl_note.opacity = 1 if note_txt else 0

                self.lbl_sub.text = sub_txt
                self.lbl_sub.height = dp(18) if sub_txt else 0
                self.lbl_sub.opacity = 1 if sub_txt else 0

                self.md_bg_color = (0.97, 0.98, 0.99, 1) if is_info else (1, 1, 1, 1)
                self.line_color = (0.90, 0.91, 0.94, 1)
                return super().refresh_view_attrs(rv, index, {})

        rv_det = _SmoothRecycleView(size_hint=(1, 1))
        lm_det = RecycleBoxLayout(
            default_size=(None, dp(78)),
            default_size_hint=(1, None),
            size_hint_y=None,
            orientation='vertical',
            spacing=dp(5),
            padding=[dp(2), dp(2)],
        )
        lm_det.bind(minimum_height=lm_det.setter('height'))
        lm_det.viewclass = _PendingDetailsItemRow
        rv_det.add_widget(lm_det)
        rv_det.viewclass = _PendingDetailsItemRow
        content.add_widget(rv_det)
        self._preserve_rv_scroll_on_append(rv_det, rv_rows, reset=True)

        actions = MDBoxLayout(orientation='vertical', spacing=dp(8), size_hint=(1, None), adaptive_height=True, padding=[0, dp(4), 0, 0])
        if sync_err:
            actions.add_widget(self._ui_card_btn('RÉESSAYER SYNC', (0.09, 0.44, 0.84, 1), icon='cloud-sync', height=46, radius=12, elevation=1, on_release=_retry_sync))
        actions.add_widget(self._ui_card_btn('FERMER', (0.92, 0.93, 0.95, 1), text_color=(0.35, 0.35, 0.4, 1), height=46, on_release=lambda x: self.srv_dialog.dismiss()))
        content.add_widget(actions)

        self.srv_dialog = MDDialog(title='', type='custom', content_cls=content, size_hint=(0.96, None), radius=[18, 18, 18, 18], buttons=[])
        self._fit_dialog(self.srv_dialog, top_pad=14, side_pad=14, bottom_pad=12, spacer_top=0)
        self.srv_dialog.open()

    def handle_server_history_item(self, item_data: dict):
        if getattr(self, 'pending_dialog', None):
            self.pending_dialog.dismiss()
        self.notify('Chargement des détails...', 'info')
        url = f"{self.api_base}/api/get_transaction_details?id={item_data['id']}&is_transfer=false"

        def _on_ok(req, res):
            if not isinstance(res, dict) or res.get('status') == 'error':
                self.notify('Erreur chargement détails', 'error')
                return
            for k in ('purchase_location', 'location', 'payment_method', 'paid_amount'):
                if k in res and res.get(k) is not None:
                    item_data[k] = res[k]
            self.show_server_transaction_details(item_data, res)

        UrlRequest(url, on_success=_on_ok, on_failure=lambda r, e: self.notify('Erreur chargement détails', 'error'), on_error=lambda r, e: self.notify('Erreur connexion', 'error'))

    def show_server_transaction_details(self, header_data: dict, result: dict):
        from kivy.uix.recycleboxlayout import RecycleBoxLayout

        if getattr(self, 'srv_dialog', None):
            try:
                self.srv_dialog.dismiss()
            except Exception:
                pass
            self.srv_dialog = None

        items = result.get('items', [])
        real_paid = result.get('paid_amount')
        if real_paid is None:
            real_paid = header_data.get('paid_amount', 0)
        paid_val = FinancialEngine.to_decimal(real_paid)
        header_data['paid_amount'] = float(paid_val)
        if result.get('payment_method') is not None:
            header_data['payment_method'] = result.get('payment_method', '')

        entity_name = str(header_data.get('entity', ''))
        is_comptoir = ServerProtocol.is_default_entity_name(entity_name)

        prefix = str(header_data.get('desc', ''))[:2].upper()
        full_desc = str(header_data.get('desc', '')).lower()
        amount = FinancialEngine.to_decimal(header_data.get('amount', 0))

        display_total = FinancialEngine.to_decimal(result.get('final_total', 0))
        if display_total == 0 and items:
            for item in items:
                p = FinancialEngine.to_decimal(item.get('price', 0))
                q = FinancialEngine.to_decimal(item.get('qty', 0))
                display_total += FinancialEngine.quantize_money(p * q)
        timbre_to_show = FinancialEngine.to_decimal(result.get('stamp_duty', 0))

        main_docs = (DOC_BT, DOC_BV, DOC_BA, DOC_BI)
        is_financial_op = prefix not in main_docs
        if is_financial_op:
            if amount < 0:
                is_reg = any(k in full_desc for k in ('règlement', 'reglement', 'سداد'))
                type_str = 'Règlement' if is_reg else 'Versement'
                doc_icon = 'cash-refund' if is_reg else 'cash-plus'
                amount_color = (0.88, 0.45, 0, 1) if is_reg else (0.04, 0.62, 0.25, 1)
                doc_bg = (1, 0.95, 0.9, 1) if is_reg else (0.93, 1, 0.94, 1)
                display_amt_str = f'+ {FinancialEngine.format_money(abs(amount))}'
            else:
                type_str = 'Crédit / Dette'
                doc_icon = 'notebook-edit'
                amount_color = (0.82, 0.12, 0.12, 1)
                doc_bg = (1, 0.94, 0.94, 1)
                display_amt_str = f'- {FinancialEngine.format_money(abs(amount))}'
        else:
            type_str = DOC_LABELS_FR.get(prefix, 'Opération')
            vis = DOC_VISUALS.get(prefix, {'icon': 'file-document', 'color': (0.2, 0.3, 0.5, 1), 'bg': (0.96, 0.97, 0.99, 1)})
            doc_icon, amount_color, doc_bg = vis['icon'], vis['color'], vis['bg']
            display_amt_str = FinancialEngine.format_money(display_total)

        can_edit = self.is_admin_mode and self.is_server_reachable and is_financial_op

        content = MDBoxLayout(orientation='vertical', spacing=dp(10), size_hint_y=None, height=min(dp(610), Window.height * 0.85), padding=[0, 0, 0, 0])

        top_bar = MDBoxLayout(orientation='horizontal', size_hint=(1, None), height=dp(38), spacing=dp(8))
        top_bar.add_widget(MDLabel(text='Détails', font_style='H6', bold=True, theme_text_color='Primary', valign='center'))
        if self.is_admin_mode:
            top_bar.add_widget(
                self._ui_icon_pill(
                    'trash-can-outline',
                    (1, 0.93, 0.93, 1),
                    (0.82, 0.12, 0.12, 1),
                    on_release=lambda x: self.confirm_delete_server_transaction(header_data),
                    border_color=(0.94, 0.74, 0.74, 1),
                    size_dp=36,
                    icon_size='19sp',
                )
            )
        content.add_widget(top_bar)

        header_box = MDCard(orientation='vertical', size_hint=(1, None), adaptive_height=True, padding=dp(12), spacing=dp(6), md_bg_color=doc_bg, line_color=(amount_color[0], amount_color[1], amount_color[2], 0.25), line_width=1, radius=[14], elevation=0)
        top_info = MDBoxLayout(orientation='horizontal', size_hint_y=None, height=dp(42), spacing=dp(10))
        top_info.add_widget(self._ui_icon_pill(doc_icon, (1, 1, 1, 0.9), amount_color, size_dp=40, radius=20, icon_size='22sp'))
        title_col = MDBoxLayout(orientation='vertical', pos_hint={'center_y': 0.5}, spacing=dp(2))
        title_col.add_widget(MDLabel(text=self.fix_text(type_str), bold=True, font_style='Subtitle1', theme_text_color='Primary', adaptive_height=True))
        ref_txt = header_data.get('desc', '')
        date_str = str(header_data.get('time', ''))[:16]
        title_col.add_widget(MDLabel(text=self.fix_text(f'{ref_txt}  •  {date_str}' if ref_txt else date_str), font_style='Caption', theme_text_color='Secondary', adaptive_height=True))
        top_info.add_widget(title_col)
        header_box.add_widget(top_info)
        header_box.add_widget(MDSeparator(height=dp(1), color=(0, 0, 0, 0.08)))
        header_box.add_widget(self._ui_wrap_label(self.fix_text(entity_name), font_style='Subtitle2', bold=True, theme_color='Primary', min_h=20))

        if timbre_to_show > 0:
            header_box.add_widget(MDLabel(text=f'Droit de timbre : {FinancialEngine.format_money(timbre_to_show)}', theme_text_color='Custom', text_color=(0.5, 0, 0.5, 1), bold=True, font_style='Caption', adaptive_height=True))
        header_box.add_widget(MDLabel(text=f'Montant : {display_amt_str}', theme_text_color='Custom', text_color=amount_color, bold=True, font_style='H5', adaptive_height=True))
        if not is_financial_op:
            paid_dec = display_total if is_comptoir else paid_val
            diff = FinancialEngine.quantize_money(display_total - paid_dec)
            if abs(diff) < Decimal('0.05'):
                header_box.add_widget(MDLabel(text='Statut : Payée', theme_text_color='Custom', text_color=(0, 0.62, 0.2, 1), bold=True, font_style='Subtitle2', adaptive_height=True))
            else:
                pay_row = MDBoxLayout(orientation='horizontal', size_hint_y=None, height=dp(22), spacing=dp(8))
                pay_row.add_widget(MDLabel(text=f'Versé : {FinancialEngine.format_money(paid_dec)}', theme_text_color='Custom', text_color=(0, 0.6, 0.2, 1), bold=True, font_style='Caption'))
                if diff > Decimal('0.05'):
                    pay_row.add_widget(MDLabel(text=f'Crédit : {FinancialEngine.format_money(diff)}', theme_text_color='Custom', text_color=(0.85, 0, 0, 1), bold=True, font_style='Caption', halign='right'))
                header_box.add_widget(pay_row)
        content.add_widget(header_box)

        rv_rows = []
        if items:
            for item in items:
                qty = FinancialEngine.to_decimal(item.get('qty', 0))
                price = FinancialEngine.to_decimal(item.get('price', 0))
                total_line = FinancialEngine.quantize_money(qty * price)
                note_s = str(item.get('note', '') or '').strip()
                rv_rows.append({
                    'item_title': self.fix_text(item.get('name', '')),
                    'item_note': self.fix_text(f'Note : {note_s}') if note_s else '',
                    'item_sub': f'{FinancialEngine.format_qty(qty)} x {FinancialEngine.format_money(price)} = {FinancialEngine.format_money(total_line)}',
                    'sub_color': [0.42, 0.46, 0.52, 1],
                    'is_info': False,
                })
        elif is_financial_op:
            note_txt = str(header_data.get('desc', '')).strip() or 'Opération financière (Caisse)'
            rv_rows.append({
                'item_title': self.fix_text(note_txt),
                'item_note': '',
                'item_sub': 'Opération financière',
                'sub_color': [0.42, 0.46, 0.52, 1],
                'is_info': True,
            })
        else:
            rv_rows.append({
                'item_title': 'Aucun article',
                'item_note': '',
                'item_sub': '',
                'sub_color': [0.5, 0.5, 0.5, 1],
                'is_info': True,
            })

        class _DetailsItemRow(RecycleDataViewBehavior, MDCard):
            def __init__(self, **kwargs):
                super().__init__(**kwargs)
                self.orientation = 'vertical'
                self.size_hint_y = None
                self.height = dp(78)
                self.radius = [10]
                self.elevation = 0
                self.line_width = 1
                self.padding = [dp(10), dp(6), dp(10), dp(6)]
                self.spacing = dp(2)

                self.lbl_name = MDLabel(
                    text='',
                    font_name='ArabicFont',
                    font_size='14.5sp',
                    bold=True,
                    theme_text_color='Primary',
                    halign='left',
                    valign='center',
                    max_lines=2,
                    shorten=True,
                    shorten_from='right',
                    size_hint_y=1,
                )
                self.lbl_name.bind(size=lambda inst, val: setattr(inst, 'text_size', val))

                self.lbl_note = MDLabel(
                    text='',
                    font_name='ArabicFont',
                    font_size='11.5sp',
                    bold=True,
                    theme_text_color='Custom',
                    text_color=(0.6, 0.35, 0, 1),
                    halign='left',
                    valign='center',
                    max_lines=1,
                    shorten=True,
                    size_hint_y=None,
                    height=0,
                    opacity=0,
                )

                self.lbl_sub = MDLabel(
                    text='',
                    font_name='ArabicFont',
                    font_size='13sp',
                    bold=True,
                    theme_text_color='Custom',
                    halign='left',
                    valign='center',
                    max_lines=1,
                    shorten=True,
                    size_hint_y=None,
                    height=dp(18),
                )

                self.add_widget(self.lbl_name)
                self.add_widget(self.lbl_note)
                self.add_widget(self.lbl_sub)

            def refresh_view_attrs(self, rv, index, data):
                self.index = index
                is_info = bool(data.get('is_info', False))
                sub_txt = data.get('item_sub', '')
                note_txt = data.get('item_note', '')

                self.lbl_name.text = data.get('item_title', '')
                self.lbl_name.halign = 'center' if (is_info and not sub_txt) else 'left'

                self.lbl_note.text = note_txt
                self.lbl_note.height = dp(15) if note_txt else 0
                self.lbl_note.opacity = 1 if note_txt else 0

                self.lbl_sub.text = sub_txt
                self.lbl_sub.text_color = data.get('sub_color', [0.42, 0.46, 0.52, 1])
                self.lbl_sub.height = dp(18) if sub_txt else 0
                self.lbl_sub.opacity = 1 if sub_txt else 0

                self.md_bg_color = (0.97, 0.98, 0.99, 1) if is_info else (1, 1, 1, 1)
                self.line_color = (0.90, 0.91, 0.94, 1)
                return super().refresh_view_attrs(rv, index, {})

        rv_det = _SmoothRecycleView(size_hint=(1, 1))
        lm_det = RecycleBoxLayout(
            default_size=(None, dp(78)),
            default_size_hint=(1, None),
            size_hint_y=None,
            orientation='vertical',
            spacing=dp(5),
            padding=[dp(2), dp(2)],
        )
        lm_det.bind(minimum_height=lm_det.setter('height'))
        lm_det.viewclass = _DetailsItemRow
        rv_det.add_widget(lm_det)
        rv_det.viewclass = _DetailsItemRow
        content.add_widget(rv_det)
        self._preserve_rv_scroll_on_append(rv_det, rv_rows, reset=True)

        actions = MDBoxLayout(orientation='vertical', spacing=dp(8), size_hint=(1, None), adaptive_height=True, padding=[0, dp(4), 0, 0])

        sig_payload = {
            'id': header_data.get('id'),
            'type': prefix,
            'desc': header_data.get('desc', ''),
            'time': header_data.get('time'),
            'entity': entity_name,
            'entity_id': header_data.get('entity_id'),
            'amount': header_data.get('amount'),
            'paid': header_data.get('paid_amount'),
            'timbre': str(timbre_to_show),
            'payment_method': header_data.get('payment_method', ''),
            'items': items,
        }
        actions.add_widget(
            self._ui_card_btn(
                'DOCUMENT A4',
                (1, 0.93, 0.93, 1),
                text_color=(0.82, 0.14, 0.14, 1),
                icon='file-pdf-box',
                height=44,
                radius=10,
                font_size='14sp',
                border_color=(0.94, 0.74, 0.74, 1),
                on_release=lambda x: self._open_smart_pdf_dialog(header_data.get('id'), prefix, header_data.get('desc', ''), sig_payload=sig_payload),
            )
        )

        if can_edit:
            actions.add_widget(self._ui_card_btn('MODIFIER', (0.0, 0.58, 0.38, 1), icon='pencil-outline', height=44, radius=10, font_size='13.5sp', on_release=lambda x: self.load_server_transaction_for_edit(header_data, items)))

        actions.add_widget(self._ui_card_btn('FERMER', (0.92, 0.93, 0.95, 1), text_color=(0.35, 0.35, 0.4, 1), height=46, on_release=lambda x: self.srv_dialog.dismiss()))
        content.add_widget(actions)

        self.srv_dialog = MDDialog(
            title='',
            type='custom',
            content_cls=content,
            size_hint=(0.96, None),
            radius=[18, 18, 18, 18],
            buttons=[],
        )
        self._fit_dialog(self.srv_dialog, top_pad=14, side_pad=14, bottom_pad=12, spacer_top=0)
        self.srv_dialog.open()

    def _get_download_fallback_dir(self) -> str:
        if platform == 'android':
            try:
                from jnius import autoclass
                env = autoclass('android.os.Environment')
                dl = env.getExternalStoragePublicDirectory(env.DIRECTORY_DOWNLOADS).getAbsolutePath()
                os.makedirs(dl, exist_ok=True)
                probe = os.path.join(dl, '.magpro_probe')
                with open(probe, 'w', encoding='utf-8') as f:
                    f.write('1')
                os.remove(probe)
                return dl
            except Exception:
                try:
                    if PythonActivity is not None:
                        from jnius import autoclass
                        env = autoclass('android.os.Environment')
                        ext_dl = PythonActivity.mActivity.getExternalFilesDir(env.DIRECTORY_DOWNLOADS)
                        if ext_dl is not None:
                            p = ext_dl.getAbsolutePath()
                            os.makedirs(p, exist_ok=True)
                            return p
                except Exception:
                    pass
                return self.user_data_dir
        dl = os.path.join(os.path.expanduser('~'), 'Downloads')
        os.makedirs(dl, exist_ok=True)
        return dl

    def _save_bytes_to_downloads(self, filename: str, raw_bytes: bytes, mime_type: str) -> tuple:
        if platform == 'android':
            try:
                from jnius import autoclass
                version_cls = autoclass('android.os.Build$VERSION')
                if version_cls.SDK_INT >= 29 and PythonActivity is not None:
                    MediaStoreDownloads = autoclass('android.provider.MediaStore$Downloads')
                    MediaColumns = autoclass('android.provider.MediaStore$MediaColumns')
                    ContentValues = autoclass('android.content.ContentValues')
                    Environment = autoclass('android.os.Environment')

                    values = ContentValues()
                    values.put(MediaColumns.DISPLAY_NAME, str(filename))
                    values.put(MediaColumns.MIME_TYPE, str(mime_type))
                    values.put(MediaColumns.RELATIVE_PATH, str(Environment.DIRECTORY_DOWNLOADS))

                    resolver = PythonActivity.mActivity.getContentResolver()
                    uri = resolver.insert(MediaStoreDownloads.EXTERNAL_CONTENT_URI, values)
                    if uri is not None:
                        out_stream = resolver.openOutputStream(uri)
                        if out_stream is not None:
                            try:
                                chunk_size = 16384
                                for i in range(0, len(raw_bytes), chunk_size):
                                    out_stream.write(raw_bytes[i:i + chunk_size])
                                out_stream.flush()
                            finally:
                                out_stream.close()
                            return f'Download/{filename}', uri
            except Exception:
                pass

        out_dir = self._get_download_fallback_dir()
        os.makedirs(out_dir, exist_ok=True)
        out_path = os.path.join(out_dir, filename)
        with open(out_path, 'wb') as f:
            f.write(raw_bytes)
        return out_path, None

    def _share_or_open_exported_file(self, saved_path: str, saved_uri, mime_type: str, action: str = 'share'):
        if platform != 'android':
            try:
                if os.path.exists(saved_path):
                    if sys.platform.startswith('win'):
                        os.startfile(saved_path)
                    else:
                        webbrowser.open(saved_path)
            except Exception as exc:
                self.notify(f'Erreur ouverture : {exc}', 'error')
            return
        try:
            from jnius import autoclass, cast
            intent_cls = autoclass('android.content.Intent')
            str_cls = autoclass('java.lang.String')
            target_uri = saved_uri
            if target_uri is None:
                strict = autoclass('android.os.StrictMode')
                strict.setVmPolicy(autoclass('android.os.StrictMode$VmPolicy$Builder')().build())
                uri_cls = autoclass('android.net.Uri')
                file_cls = autoclass('java.io.File')
                target_uri = uri_cls.fromFile(file_cls(saved_path))

            if action == 'view':
                intent = intent_cls(intent_cls.ACTION_VIEW)
                intent.setDataAndType(target_uri, mime_type)
                intent.addFlags(intent_cls.FLAG_GRANT_READ_URI_PERMISSION | intent_cls.FLAG_ACTIVITY_NEW_TASK)
                cast('android.app.Activity', PythonActivity.mActivity).startActivity(intent)
            else:
                intent = intent_cls(intent_cls.ACTION_SEND)
                intent.setType(mime_type)
                intent.putExtra(intent_cls.EXTRA_STREAM, cast('android.os.Parcelable', target_uri))
                intent.addFlags(intent_cls.FLAG_GRANT_READ_URI_PERMISSION)
                try:
                    clip_cls = autoclass('android.content.ClipData')
                    intent.setClipData(clip_cls.newRawUri(str_cls(''), target_uri))
                except Exception:
                    pass
                chooser = intent_cls.createChooser(intent, str_cls(f'Partager : {os.path.basename(saved_path)}'))
                chooser.addFlags(intent_cls.FLAG_GRANT_READ_URI_PERMISSION)
                cast('android.app.Activity', PythonActivity.mActivity).startActivity(chooser)
        except Exception as exc:
            self.notify(f'Erreur partage/ouverture : {exc}', 'error')

    def _check_pdf_exists(self, saved_path: str, uri_str: str) -> bool:
        if uri_str and platform == 'android' and PythonActivity is not None:
            try:
                from jnius import autoclass
                uri_obj = autoclass('android.net.Uri').parse(uri_str)
                resolver = PythonActivity.mActivity.getContentResolver()
                stream = resolver.openInputStream(uri_obj)
                if stream is not None:
                    stream.close()
                    return True
            except Exception:
                return False
        return bool(saved_path and os.path.exists(saved_path))

    def _open_smart_pdf_dialog(self, trans_id, doc_type: str, file_name_hint: str, sig_payload: dict | None = None):
        if getattr(self, 'smart_pdf_dialog', None):
            try:
                self.smart_pdf_dialog.dismiss()
            except Exception:
                pass

        safe_name = re.sub(r'[\\/:*?"<>|\r\n\t]+', '_', str(file_name_hint or f'{doc_type}_{trans_id}')).strip()
        if not safe_name:
            safe_name = f'{doc_type}_{trans_id}'
        fname = f'{safe_name}.pdf'

        doc_sig = hashlib.sha256(
            json.dumps(sig_payload or {'id': trans_id, 'type': doc_type, 'hint': safe_name}, sort_keys=True, default=str).encode('utf-8')
        ).hexdigest()
        state_key = f'pdf_state_{doc_type}_{trans_id}'
        cached = self.store.get(state_key) if self.store and self.store.exists(state_key) else {}

        is_downloaded_fresh = (
            isinstance(cached, dict)
            and cached.get('sig') == doc_sig
            and self._check_pdf_exists(cached.get('path', ''), cached.get('uri', ''))
        )

        state_box = {
            'ready': is_downloaded_fresh,
            'path': cached.get('path', '') if is_downloaded_fresh else '',
            'uri_str': cached.get('uri', '') if is_downloaded_fresh else '',
            'fname': cached.get('fname', fname) if is_downloaded_fresh else fname,
            'busy': False,
            'dismissed': False,
        }

        content = MDBoxLayout(orientation='vertical', spacing=dp(12), size_hint_y=None, adaptive_height=True, padding=[0, dp(2), 0, dp(2)])
        badge = self._ui_icon_pill(
            'file-check-outline' if is_downloaded_fresh else 'file-pdf-box',
            (0.90, 0.98, 0.92, 1) if is_downloaded_fresh else (1, 0.93, 0.93, 1),
            (0.04, 0.62, 0.25, 1) if is_downloaded_fresh else (0.82, 0.16, 0.16, 1),
            size_dp=56,
            radius=28,
            icon_size='28sp',
        )
        badge.pos_hint = {'center_x': 0.5}
        content.add_widget(badge)
        content.add_widget(MDLabel(text='Document A4', halign='center', font_style='H6', bold=True, theme_text_color='Primary', size_hint_y=None, height=dp(28)))

        info_card = MDCard(orientation='vertical', padding=[dp(12), dp(10)], spacing=dp(6), radius=[12], elevation=0, md_bg_color=(0.95, 0.97, 1, 1), line_color=(0.84, 0.88, 0.95, 1), line_width=1, size_hint_y=None, adaptive_height=True)
        lbl_status = self._ui_wrap_label(
            f"Déjà téléchargé : {self.fix_text(state_box['fname'])}" if is_downloaded_fresh else f'Document {self.fix_text(safe_name)} prêt à télécharger ou partager.',
            font_style='Caption',
            bold=True,
            theme_color='Secondary',
            min_h=18,
        )
        info_card.add_widget(lbl_status)
        content.add_widget(info_card)

        btn_primary = self._ui_card_btn(
            'OUVRIR' if is_downloaded_fresh else 'TÉLÉCHARGER',
            (0.09, 0.44, 0.84, 1) if is_downloaded_fresh else (0.04, 0.62, 0.25, 1),
            icon='file-eye-outline' if is_downloaded_fresh else 'download',
            size_hint_x=0.54,
            height=48,
            font_size='12.5sp',
            elevation=1,
        )
        btn_share = self._ui_card_btn(
            'PARTAGER',
            (0.0, 0.55, 0.62, 1),
            icon='share-variant',
            size_hint_x=0.46,
            height=48,
            font_size='12.5sp',
            elevation=1,
        )

        def _parse_uri(uri_str: str):
            if uri_str and platform == 'android':
                try:
                    from jnius import autoclass
                    return autoclass('android.net.Uri').parse(uri_str)
                except Exception:
                    return None
            return None

        def _mark_downloaded(f_nm: str, saved_path: str, saved_uri):
            uri_str = str(saved_uri.toString()) if saved_uri is not None else ''
            if self.store:
                self.store.put(state_key, sig=doc_sig, path=saved_path, uri=uri_str, fname=f_nm)
            state_box['ready'] = True
            state_box['path'] = saved_path
            state_box['uri_str'] = uri_str
            state_box['fname'] = f_nm

            btn_primary.md_bg_color = (0.09, 0.44, 0.84, 1)
            btn_primary._lbl.text = 'OUVRIR'
            btn_primary._ico.icon = 'file-eye-outline'
            if hasattr(badge, '_bg_color_instr') and badge._bg_color_instr:
                badge._bg_color_instr.rgba = (0.90, 0.98, 0.92, 1)
            badge._ico.icon = 'file-check-outline'
            badge._ico.text_color = (0.04, 0.62, 0.25, 1)
            lbl_status.text = f'Enregistré dans Téléchargements : {self.fix_text(f_nm)}'

        def _download_from_server(then_action: str | None = None):
            if not self.is_server_reachable:
                self.notify('Non connecté au serveur', 'error')
                return
            if state_box['busy'] or getattr(self, '_is_downloading_pdf', False):
                self.notify('Téléchargement déjà en cours...', 'warning')
                return
            state_box['busy'] = True
            self._is_downloading_pdf = True
            btn_primary.disabled = True
            btn_share.disabled = True
            self.notify('Génération du document...', 'info')

            safe_tid = urllib.parse.quote(str(trans_id))
            safe_dtype = urllib.parse.quote(str(doc_type or ''))
            url = f'{self.api_base}/api/download_pdf?id={safe_tid}&type={safe_dtype}'
            headers = ApiClient.build_headers()

            def _worker():
                err_msg = ''
                err_level = 'error'
                saved_path = ''
                saved_uri = None
                try:
                    with requests.get(
                        url,
                        headers=headers,
                        stream=True,
                        timeout=(10, 45),
                        verify=False,
                    ) as response:
                        if response.status_code == 200:
                            ctype = str(response.headers.get('Content-Type', '') or '').lower()
                            if 'application/json' in ctype:
                                try:
                                    err_json = response.json()
                                    raw_err = err_json.get('message') or err_json.get('error') or ''
                                except Exception:
                                    raw_err = ''
                                err_msg = ServerProtocol.translate_server_error_fr(
                                    raw_err or 'Erreur serveur lors de la génération du document.'
                                )
                            else:
                                buf = bytearray()
                                for chunk in response.iter_content(chunk_size=8192):
                                    if chunk:
                                        buf.extend(chunk)
                                raw_bytes = bytes(buf)
                                if not raw_bytes.startswith(b'%PDF'):
                                    err_msg = "Le fichier reçu du serveur n'est pas valide."
                                else:
                                    saved_path, saved_uri = self._save_bytes_to_downloads(fname, raw_bytes, 'application/pdf')
                        else:
                            raw_err = ''
                            try:
                                err_json = response.json()
                                if isinstance(err_json, dict):
                                    raw_err = err_json.get('message') or err_json.get('error') or ''
                            except Exception:
                                pass
                            if raw_err:
                                err_msg = ServerProtocol.translate_server_error_fr(raw_err)
                            elif response.status_code == 403:
                                err_msg = 'Accès refusé : Code PIN serveur invalide.'
                            elif response.status_code == 401:
                                err_msg = 'Authentification requise ou refusée.'
                            elif response.status_code == 404:
                                err_msg = 'Document introuvable sur le serveur.'
                                err_level = 'warning'
                            else:
                                err_msg = f'Erreur serveur ({response.status_code})'
                except requests.exceptions.Timeout:
                    err_msg = "Délai d'attente dépassé lors du téléchargement."
                except requests.exceptions.ConnectionError:
                    err_msg = 'Serveur inaccessible ou connexion interrompue.'
                except Exception as exc:
                    err_msg = f'Erreur sauvegarde : {exc}'

                def _finish_ui(dt):
                    self._is_downloading_pdf = False
                    state_box['busy'] = False
                    btn_primary.disabled = False
                    btn_share.disabled = False
                    if err_msg:
                        self.notify(err_msg, err_level)
                        return
                    _mark_downloaded(fname, saved_path, saved_uri)
                    self.notify(f'Document enregistré : {fname}', 'success')
                    if state_box['dismissed']:
                        return
                    if then_action == 'share':
                        self._share_or_open_exported_file(saved_path, saved_uri, 'application/pdf', action='share')
                    elif then_action == 'view':
                        self._share_or_open_exported_file(saved_path, saved_uri, 'application/pdf', action='view')

                Clock.schedule_once(_finish_ui, 0)

            threading.Thread(target=_worker, daemon=True).start()

        def _on_primary_tap(*args):
            if state_box['busy']:
                return
            if state_box['ready'] and self._check_pdf_exists(state_box['path'], state_box['uri_str']):
                self._share_or_open_exported_file(state_box['path'], _parse_uri(state_box['uri_str']), 'application/pdf', action='view')
            else:
                _download_from_server(then_action=None)

        def _on_share_tap(*args):
            if state_box['busy']:
                return
            if state_box['ready'] and self._check_pdf_exists(state_box['path'], state_box['uri_str']):
                self._share_or_open_exported_file(state_box['path'], _parse_uri(state_box['uri_str']), 'application/pdf', action='share')
            else:
                _download_from_server(then_action='share')

        btn_primary.bind(on_release=_on_primary_tap)
        btn_share.bind(on_release=_on_share_tap)

        actions_row = MDBoxLayout(orientation='horizontal', spacing=dp(8), size_hint=(1, None), height=dp(48))
        actions_row.add_widget(btn_primary)
        actions_row.add_widget(btn_share)
        content.add_widget(actions_row)
        content.add_widget(
            self._ui_card_btn(
                'FERMER',
                (0.92, 0.93, 0.95, 1),
                text_color=(0.35, 0.35, 0.4, 1),
                height=44,
                on_release=lambda x: self.smart_pdf_dialog.dismiss() if getattr(self, 'smart_pdf_dialog', None) else None,
            )
        )

        self.smart_pdf_dialog = MDDialog(
            title='',
            type='custom',
            content_cls=content,
            radius=[20, 20, 20, 20],
            size_hint=(0.94, None),
            buttons=[],
        )
        self.smart_pdf_dialog.bind(on_dismiss=lambda *_: state_box.__setitem__('dismissed', True))
        self._fit_dialog(self.smart_pdf_dialog, top_pad=16, side_pad=14, bottom_pad=14, spacer_top=0)
        self.smart_pdf_dialog.open()

    def confirm_delete_server_transaction(self, item_data: dict):
        self.confirm_del_dialog = self._ui_confirm_dialog(
            title='Confirmer la suppression',
            message='Êtes-vous sûr de vouloir supprimer cette opération ?\nLe stock et le solde seront ajustés.',
            confirm_text='SUPPRIMER',
            cancel_text='NON',
            icon='trash-can-outline',
            confirm_icon='trash-can-outline',
            on_confirm=lambda: self._execute_delete(item_data),
        )

    def _execute_delete(self, item_data: dict):
        if getattr(self, 'srv_dialog', None):
            self.srv_dialog.dismiss()
        trans_id = item_data['id']

        def _on_ok(req, res):
            if isinstance(res, dict) and res.get('status') == 'error':
                self.show_server_error_dialog('Suppression refusée', ServerProtocol.translate_server_error_fr(res.get('message', '')))
                return
            self.notify('Supprimé avec succès', 'success')
            self.fetch_admin_stats(show_notification=False)
            if getattr(self, 'pending_dialog', None) and self.pending_dialog.parent:
                self.refresh_history_list()
            if getattr(self, 'entity_hist_dialog', None) and self.entity_hist_dialog.parent and getattr(self, 'history_target_entity', None):
                self.filter_entity_history_list('auj')
            if getattr(self, 'mgmt_dialog', None) and self.mgmt_dialog.parent:
                self.fetch_entities(self.current_entity_type_mgmt)

        def _on_fail(req, err):
            _, msg = ApiClient.extract_error_message(req, err)
            self.show_server_error_dialog('Échec suppression', msg)

        UrlRequest(
            f'{self.api_base}/api/delete_transaction',
            req_body=json.dumps({'server_id': trans_id, 'is_transfer': False}),
            method='POST',
            on_success=_on_ok,
            on_failure=_on_fail,
            on_error=_on_fail,
        )

    def load_server_transaction_for_edit(self, header_data: dict, items: list):
        if not self.is_server_reachable or self.is_offline_mode:
            self.notify('Modification impossible en mode hors ligne.', 'error')
            return
        if items:
            self.notify('Seules les opérations financières isolées peuvent être modifiées.', 'info')
            return

        for d_attr in ('srv_dialog', 'entity_hist_dialog', 'mgmt_dialog', 'pending_dialog'):
            dlg = getattr(self, d_attr, None)
            if dlg:
                try:
                    dlg.dismiss()
                except Exception:
                    pass

        if not self.all_clients and self.cache_store.exists('clients'):
            self.all_clients = self.cache_store.get('clients').get('data', [])
        if not self.all_suppliers and self.cache_store.exists('suppliers'):
            self.all_suppliers = self.cache_store.get('suppliers').get('data', [])

        self.current_editing_date = header_data.get('time') or header_data.get('timestamp')
        search_name = str(header_data.get('entity', '')).strip()
        search_id = header_data.get('entity_id')
        amount = float(header_data.get('amount', 0))
        full_desc = str(header_data.get('desc', '')).lower()

        ent_pool = self.all_clients + self.all_suppliers
        found_entity = None
        if search_id:
            found_entity = next((e for e in ent_pool if str(e.get('id')) == str(search_id)), None)
        if not found_entity and search_name and not ServerProtocol.is_default_entity_name(search_name):
            s_low = search_name.lower()
            found_entity = next((e for e in ent_pool if str(e.get('name', '')).strip().lower() == s_low), None)

        is_supp_op = any(k in full_desc for k in ('règlement', 'reglement', 'سداد', 'fournisseur'))
        if found_entity and any(s['id'] == found_entity['id'] for s in self.all_suppliers):
            is_supp_op = True
        self.current_mode = 'supplier_payment' if is_supp_op else 'client_payment'
        self.editing_transaction_key = 'SERVER_EDIT_MODE'
        self.current_editing_server_id = header_data['id']
        self.selected_entity = found_entity or {'id': search_id, 'name': search_name or 'Tiers'}
        self.show_simple_payment_dialog(amount=-amount)

    def go_back(self):
        try:
            Window.release_all_keyboards()
            cur = self.sm.current
            if cur == 'cart':
                self.back_to_order()
                return
            if cur == 'order':
                was_table_order = self.current_table is not None
                self.cart = []
                self.current_table = None
                self.current_seat = 0
                self.current_editing_server_id = None
                self.current_editing_date = None
                self.update_cart_btn()
                if was_table_order or not self.is_admin_mode:
                    self.update_tables_header()
                    self.sm.transition.direction = 'right'
                    self.sm.current = 'tables'
                    self._last_tables_sig = None
                    if self.cache_store.exists('tables'):
                        self.update_tables(None, self.cache_store.get('tables')['data'])
                    if self.is_server_reachable and not self.is_offline_mode:
                        Clock.schedule_once(lambda dt: self.fetch_tables(manual=True), 0.15)
                    self.start_refresh()
                else:
                    self.sm.transition.direction = 'right'
                    self.sm.current = 'dashboard'
                    self.start_admin_auto_refresh()
                return
            if cur == 'manage_products':
                self.sm.transition.direction = 'right'
                self.sm.current = 'dashboard'
                self.start_admin_auto_refresh()
                return
        except Exception:
            self.sm.current = 'dashboard' if self.is_admin_mode else 'tables'

    def on_keyboard(self, window, key, scancode, codepoint, modifier):
        if key == 27:
            self.handle_back_button()
            return True
        return False

    def handle_back_button(self):
        act_dlg = getattr(self, 'activation_dialog_ref', None)
        if act_dlg and act_dlg.parent:
            if getattr(self, '_activation_trial_expired', True):
                return
            self.continue_trial(act_dlg)
            return

        win_children = list(Window.children)
        if win_children and isinstance(win_children[0], MDDatePicker):
            win_children[0].dismiss()
            return

        dialogs = (
            'note_dialog', 'smart_pdf_dialog', 'pdf_ready_dialog', 'server_alert_dialog',
            'exp_cat_dialog', '_active_filter_dialog', 'hist_filter_dialog',
            'del_exp_dialog', 'confirm_del_dialog', 'del_confirm_dialog', 'del_conf_dialog',
            'dialog_edit_note', 'addons_dialog', 'dialog_note', 'dialog_vr_info',
            'dialog_move_confirm', 'dialog_empty_options', 'dialog_move_select', 'dialog_chairs',
            'dialog_qs', 'dialog_pending', 'download_dialog', 'simple_pay_dialog',
            'zoom_dialog', 'family_dialog', 'filter_dialog', 'options_dialog',
            'ae_dialog', 'entity_hist_dialog', 'srv_dialog',
            'pending_dialog', 'history_exp_dialog', 'expense_dialog', 'mgmt_dialog',
            'dialog_select_resto', 'dialog_edit_srv', 'dialog_restaurants',
            'login_error_dialog', 'logout_diag', 'exit_dialog', 'dialog',
        )
        open_dialogs = []
        seen_ids = set()
        for idx, d_name in enumerate(dialogs):
            d = getattr(self, d_name, None)
            if d and d.parent and id(d) not in seen_ids:
                seen_ids.add(id(d))
                z_idx = win_children.index(d) if d in win_children else (10000 + idx)
                open_dialogs.append((z_idx, d_name, d))
        if open_dialogs:
            open_dialogs.sort(key=lambda item: item[0])
            _, top_name, top_dlg = open_dialogs[0]
            try:
                top_dlg.dismiss()
            except Exception:
                pass
            setattr(self, top_name, None)
            if top_name == 'dialog_chairs':
                self.start_refresh()
            return

        cur_screen = self.sm.current
        if cur_screen in ('cart', 'order', 'manage_products'):
            self.go_back()
        elif cur_screen == 'tables':
            if self.move_mode:
                self.cancel_move(True)
            else:
                self.show_exit_confirmation()
        elif cur_screen in ('dashboard', 'login'):
            self.show_exit_confirmation()

    def show_exit_confirmation(self):
        def _hard_exit():
            self.stop_refresh()
            self.stop_admin_auto_refresh()
            self.stop()
            sys.exit(0)

        self.exit_dialog = self._ui_confirm_dialog(
            title='Fermeture',
            message="Voulez-vous vraiment quitter l'application ?",
            confirm_text='OUI, QUITTER',
            cancel_text='NON',
            icon='power',
            confirm_icon='power',
            accent_color=(0.82, 0.12, 0.12, 1),
            soft_bg=(0.96, 0.97, 0.99, 1),
            border_color=(0.88, 0.90, 0.94, 1),
            on_confirm=_hard_exit,
        )


# ================= 8. RAPPORT D'ERREURS GLOBAL & POINT D'ENTRÉE ===========================

def send_error_to_telegram(error_traceback: str, error_type: str = 'Erreur Système'):
    if 'GITHUB_SECRET' in TELEGRAM_BOT_TOKEN or 'GITHUB_SECRET' in TELEGRAM_ADMIN_ID:
        return

    def _worker():
        device_id = get_device_id_str()
        err_type_map = {
            'Console Exception Hook': 'Exception Non Gérée (Console)',
            'App Critical Crash': "Arrêt Critique de l'Application",
            'Crash Application': "Arrêt Critique de l'Application",
        }
        error_type_fr = err_type_map.get(str(error_type), str(error_type))
        time_now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        safe_tb = str(error_traceback or '').replace('```', "'''")
        if len(safe_tb) > 3500:
            safe_tb = '... [TRONQUÉ] ...\n' + safe_tb[-3500:]
        msg = (
            f"🚨 *RAPPORT D'ERREUR - {APP_NAME}* 🚨\n\n"
            f"🏷 *Version :* `v{APP_VERSION}`\n"
            f"📱 *Appareil :* `{device_id}`\n"
            f"⏰ *Heure :* `{time_now}`\n"
            f"📌 *Type :* {error_type_fr}\n\n"
            f"🛠 *Détails :*\n```python\n{safe_tb}\n```"
        )
        try:
            requests.post(
                f'https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage',
                json={'chat_id': TELEGRAM_ADMIN_ID, 'text': msg, 'parse_mode': 'Markdown'},
                timeout=10,
            )
        except Exception:
            pass

    threading.Thread(target=_worker, daemon=True).start()


def console_excepthook(exc_type, exc_value, exc_tb):
    traceback.print_exception(exc_type, exc_value, exc_tb)
    err_msg = ''.join(traceback.format_exception(exc_type, exc_value, exc_tb))
    send_error_to_telegram(err_msg, error_type='Console Exception Hook')


sys.excepthook = console_excepthook

if __name__ == '__main__':
    try:
        RestaurantApp().run()
    except Exception:
        err_msg = traceback.format_exc()
        send_error_to_telegram(err_msg, error_type='App Critical Crash')
        try:
            with open('crash_log.txt', 'w', encoding='utf-8') as f:
                f.write(err_msg)
        except Exception:
            pass
