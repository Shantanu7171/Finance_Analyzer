import ast
import importlib.util
import os
from pathlib import Path
from unittest import mock

from django.conf import settings
from django.core.cache import cache
from django.core.exceptions import ImproperlyConfigured
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from rest_framework.test import APIClient

from accounts.models import User


class SettingsSecurityTests(TestCase):
    def _extract_default_settings_module(self, filename):
        path = Path(settings.BASE_DIR) / 'finance_ai' / filename
        tree = ast.parse(path.read_text(encoding='utf-8'))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == 'setdefault'
                and len(node.args) == 2
                and isinstance(node.args[0], ast.Constant)
                and node.args[0].value == 'DJANGO_SETTINGS_MODULE'
                and isinstance(node.args[1], ast.Constant)
            ):
                return node.args[1].value
        return None

    def _load_production_settings(self, env_overrides):
        prod_path = Path(settings.BASE_DIR) / 'finance_ai' / 'settings' / 'production.py'
        spec = importlib.util.spec_from_file_location('finance_ai.settings._prod_test', prod_path)
        module = importlib.util.module_from_spec(spec)
        with mock.patch.dict(os.environ, env_overrides, clear=True):
            spec.loader.exec_module(module)
        return module

    def test_wsgi_defaults_to_production_settings(self):
        self.assertEqual(self._extract_default_settings_module('wsgi.py'), 'finance_ai.settings.production')

    def test_asgi_defaults_to_production_settings(self):
        self.assertEqual(self._extract_default_settings_module('asgi.py'), 'finance_ai.settings.production')

    def test_production_requires_secret_key(self):
        with self.assertRaises(ImproperlyConfigured):
            self._load_production_settings({'DATABASE_URL': 'sqlite:///:memory:'})

    def test_production_rejects_blank_secret_key(self):
        with self.assertRaises(ImproperlyConfigured):
            self._load_production_settings({
                'DATABASE_URL': 'sqlite:///:memory:',
                'SECRET_KEY': '   ',
            })

    def test_production_defaults_debug_false_and_no_wildcard_host(self):
        module = self._load_production_settings({
            'DATABASE_URL': 'sqlite:///:memory:',
            'SECRET_KEY': 'a-strong-random-production-secret-key',
        })
        self.assertFalse(module.DEBUG)
        self.assertNotIn('*', module.ALLOWED_HOSTS)
        self.assertTrue(len(module.ALLOWED_HOSTS) > 0)

    def test_production_rejects_wildcard_allowed_hosts(self):
        with self.assertRaises(ImproperlyConfigured):
            self._load_production_settings({
                'DATABASE_URL': 'sqlite:///:memory:',
                'SECRET_KEY': 'a-strong-random-production-secret-key',
                'ALLOWED_HOSTS': '*,example.com',
            })


class RegisterPasswordValidationTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.url = reverse('api:register')

    def test_rejects_short_password(self):
        res = self.client.post(self.url, {
            'name': 'Alice',
            'email': 'alice@example.com',
            'password': '123',
        }, format='json')
        self.assertEqual(res.status_code, 400)
        self.assertIn('password', res.data)

    def test_rejects_common_password(self):
        res = self.client.post(self.url, {
            'name': 'Alice',
            'email': 'alice@example.com',
            'password': 'password',
        }, format='json')
        self.assertEqual(res.status_code, 400)
        self.assertIn('password', res.data)

    def test_rejects_numeric_only_password(self):
        res = self.client.post(self.url, {
            'name': 'Alice',
            'email': 'alice@example.com',
            'password': '9876543210',
        }, format='json')
        self.assertEqual(res.status_code, 400)
        self.assertIn('password', res.data)

    def test_rejects_password_similar_to_email(self):
        res = self.client.post(self.url, {
            'name': 'Alice',
            'email': 'superuniquealice@example.com',
            'password': 'superuniquealice1!',
        }, format='json')
        self.assertEqual(res.status_code, 400)
        self.assertIn('password', res.data)

    def test_accepts_strong_password(self):
        res = self.client.post(self.url, {
            'name': 'Alice',
            'email': 'alice@example.com',
            'password': 'Xk9!mQ7#vL2$pR8',
        }, format='json')
        self.assertEqual(res.status_code, 201)
        self.assertTrue(User.objects.filter(email='alice@example.com').exists())


class LoginRateLimitTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user(
            name='Login User',
            email='loginuser@example.com',
            password='Xk9!mQ7#vL2$pR8',
        )

    def tearDown(self):
        cache.clear()

    def test_api_login_is_rate_limited(self):
        client = APIClient()
        url = reverse('api:login')
        statuses = []
        for _ in range(7):
            res = client.post(url, {
                'email': 'loginuser@example.com',
                'password': 'wrong-password',
            }, format='json')
            statuses.append(res.status_code)
        self.assertIn(429, statuses)

    @override_settings(UI_LOGIN_RATE_LIMIT=(3, 60))
    def test_ui_login_is_rate_limited(self):
        client = Client()
        url = reverse('login')
        self.assertEqual(client.get(url).status_code, 200)
        statuses = []
        for _ in range(4):
            res = client.post(url, {
                'username': 'loginuser@example.com',
                'password': 'wrong-password',
            })
            statuses.append(res.status_code)
        self.assertIn(429, statuses)


class APIDocsAndProfileTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user_a = User.objects.create_user(
            name='Alice',
            email='alice@example.com',
            password='Xk9!mQ7#vL2$pR8',
        )

    def tearDown(self):
        cache.clear()

    def test_profile_requires_auth_and_returns_only_self(self):
        anon = APIClient()
        self.assertEqual(anon.get(reverse('api:profile')).status_code, 401)

        client = APIClient()
        client.force_authenticate(user=self.user_a)
        res = client.get(reverse('api:profile'))
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data['email'], 'alice@example.com')

    def test_openapi_schema_and_swagger_ui_available(self):
        client = Client()
        schema_res = client.get(reverse('api-schema'))
        self.assertEqual(schema_res.status_code, 200)
        self.assertIn(b'/api/expenses/', schema_res.content)

        docs_res = client.get(reverse('api-docs'))
        self.assertEqual(docs_res.status_code, 200)

        redoc_res = client.get(reverse('api-redoc'))
        self.assertEqual(redoc_res.status_code, 200)
