from django.contrib.auth import get_user_model
from django.contrib.sessions.middleware import SessionMiddleware
from django.http import HttpResponse
from django.test import RequestFactory, TestCase
from django.urls import reverse

from .middleware import CurrentShopMiddleware
from .models import Shop, ShopMembership


User = get_user_model()


class ShopSelectionTests(TestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.user = User.objects.create_user(username='testuser', password='testpass')
        self.owner = User.objects.create_user(username='owner', password='ownerpass')

        self.allowed_shop = Shop.objects.create(name='Allowed Shop', owner=self.owner)
        self.unauthorized_shop = Shop.objects.create(name='Unauthorized Shop', owner=self.owner)
        ShopMembership.objects.create(user=self.user, shop=self.allowed_shop, role='staff')

    def _build_request(self, path='/'):
        request = self.factory.get(path)
        middleware = SessionMiddleware(lambda req: HttpResponse())
        middleware.process_request(request)
        request.session.save()
        request.user = self.user
        return request

    def test_set_current_shop_allows_shop_owner_or_member(self):
        self.client.force_login(self.user)
        response = self.client.post(reverse('set_current_shop'), {'shop_id': self.allowed_shop.id})
        self.assertEqual(self.client.session.get('current_shop'), self.allowed_shop.id)
        self.assertEqual(response.status_code, 302)

    def test_middleware_rejects_unauthorized_session_shop(self):
        request = self._build_request()
        request.session['current_shop'] = self.unauthorized_shop.id
        request.session.save()

        middleware = CurrentShopMiddleware(lambda req: HttpResponse('OK'))
        response = middleware(request)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(request.session.get('current_shop'), self.allowed_shop.id)

    def test_set_current_shop_rejects_unauthorized_shop(self):
        self.client.force_login(self.user)
        response = self.client.post(reverse('set_current_shop'), {'shop_id': self.unauthorized_shop.id})
        self.assertIsNone(self.client.session.get('current_shop'))
        self.assertEqual(response.status_code, 302)

    def test_pos_is_available_without_a_shop_login(self):
        response = self.client.get(reverse('pos_view'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'New Invoice')

    def test_logout_rejects_external_redirect(self):
        self.client.force_login(self.user)

        response = self.client.get(f"{reverse('logout')}?next=https://example.com")

        self.assertRedirects(response, reverse('pos_view'), fetch_redirect_response=False)


class ShopOwnerFlowTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(username='shopowner', password='password123')
        self.shop = Shop.objects.create(name='Test Shop', owner=self.owner)
        self.developer = User.objects.create_superuser(username='dev', password='devpassword')

    def test_shop_login_success_redirects_to_dashboard(self):
        response = self.client.post(reverse('shop_login'), {
            'username': 'shopowner',
            'password': 'password123'
        })
        self.assertRedirects(response, reverse('owner_dashboard'))

    def test_shop_login_failure_shows_error(self):
        response = self.client.post(reverse('shop_login'), {
            'username': 'shopowner',
            'password': 'wrongpassword'
        })
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Invalid username or password.')

    def test_owner_dashboard_requires_login(self):
        response = self.client.get(reverse('owner_dashboard'))
        self.assertRedirects(response, f"{reverse('shop_login')}?next={reverse('owner_dashboard')}")

    def test_dev_add_shop_creates_user_and_shop(self):
        self.client.force_login(self.developer)
        response = self.client.post(reverse('dev_shops'), {
            'action': 'add_shop',
            'name': 'New Dev Shop',
            'username': 'newowner',
            'password': 'securepassword',
            'email': 'owner@example.com',
            'mobile': '1234567890',
            'gstin': '22AAAAA0000A1Z5',
            'plan_id': ''
        })
        self.assertRedirects(response, reverse('dev_shops'))
        self.assertTrue(Shop.objects.filter(name='New Dev Shop').exists())
        self.assertTrue(User.objects.filter(username='newowner').exists())
        shop = Shop.objects.get(name='New Dev Shop')
        self.assertEqual(shop.mobile, '1234567890')
        self.assertEqual(shop.gstin, '22AAAAA0000A1Z5')
