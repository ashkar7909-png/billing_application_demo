from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.db import models
from django.db.models import Count, Sum, F, DecimalField, ExpressionWrapper
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required
from django.utils.http import url_has_allowed_host_and_scheme
from functools import wraps
from datetime import timedelta
from django.utils import timezone

from .models import Shop, SubscriptionPlan, ShopSubscription, SupportTicket, TicketReply, Notification, SystemLog, Item
from django.contrib.auth import get_user_model
User = get_user_model()


# ---------------------------------------------------------------------------
# Shop-owner POS views
# ---------------------------------------------------------------------------

def shop_login(request):
    """Authenticate and log in shop owners."""
    if request.user.is_authenticated:
        return redirect('owner_dashboard')
        
    if request.method == 'POST':
        username = request.POST.get('username', '').strip()
        password = request.POST.get('password', '')
        user = authenticate(request, username=username, password=password)
        
        if user is not None:
            login(request, user)
            next_url = request.GET.get('next')
            if next_url and url_has_allowed_host_and_scheme(
                next_url, allowed_hosts={request.get_host()}, require_https=request.is_secure()
            ):
                return redirect(next_url)
            return redirect('owner_dashboard')
        else:
            messages.error(request, 'Invalid username or password.')
            
    return render(request, 'pos/shop_login.html')


def logout_view(request):
    logout(request)
    next_url = request.GET.get('next')
    if next_url and url_has_allowed_host_and_scheme(
        next_url, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        return redirect(next_url)
    return redirect('pos_view')


def pos_view(request):
    """Public shop billing screen."""
    return render(request, 'pos/billing.html')


@login_required
def add_store_item(request):
    """Allow a shop owner or staff member to add a new item to the current shop."""
    shop = getattr(request, 'shop', None)
    if not shop:
        from .models import Shop
        shop = Shop.objects.filter(is_active=True).first()
        
    if not shop:
        messages.error(request, 'No active shop found. Please configure a shop first.')
        return redirect('pos_view')

    if request.method == 'POST':
        name = (request.POST.get('name') or '').strip()
        if not name:
            messages.error(request, 'Item name is required.')
            return render(request, 'pos/add_store_item.html', {'shop': shop})

        code = (request.POST.get('code') or '').strip()
        if not code:
            code = f"ITM-{shop.id}-{Item.objects.filter(shop=shop).count() + 1:04d}"

        try:
            price = Decimal(request.POST.get('price') or '0')
            stock_quantity = Decimal(request.POST.get('stock_quantity') or '0')
            cost_price = Decimal(request.POST.get('cost_price') or '0')
        except InvalidOperation:
            messages.error(request, 'Price and stock values must be valid numbers.')
            return render(request, 'pos/add_store_item.html', {'shop': shop})

        item = Item.objects.create(
            shop=shop,
            name=name,
            code=code,
            barcode=(request.POST.get('barcode') or '').strip(),
            price=price,
            cost_price=cost_price,
            stock_quantity=stock_quantity,
            description=(request.POST.get('description') or '').strip(),
            specifications=(request.POST.get('specifications') or '').strip(),
            is_active=True,
        )
        messages.success(request, f'Item "{item.name}" added successfully.')
        return redirect('add_store_item')

    return render(request, 'pos/add_store_item.html', {'shop': shop})


@login_required
def set_current_shop(request):
    if request.method == 'POST':
        shop_id = request.POST.get('shop_id')
        if shop_id:
            try:
                shop = Shop.objects.get(id=shop_id)
                if shop.is_active and (shop.members.filter(user=request.user).exists() or shop.owner == request.user):
                    request.session['current_shop'] = shop.id
                else:
                    request.session.pop('current_shop', None)
            except Shop.DoesNotExist:
                request.session.pop('current_shop', None)
    return redirect(request.META.get('HTTP_REFERER', '/'))


@login_required
def shop_owner_dashboard(request):
    """Dashboard specifically for shop owners."""
    shop = getattr(request, 'shop', None)
    if not shop:
        from .models import Shop
        shop = Shop.objects.filter(is_active=True).first()

    # The dashboard link is always available in the sidebar. Previously, an
    # empty installation was redirected back to the billing page here, making
    # the link appear broken. Render an empty dashboard until a shop is set up.
    items = Item.objects.filter(shop=shop) if shop else Item.objects.none()
    recent_items = items.order_by('-updated_at')[:10]
    inventory_value = ExpressionWrapper(
        F('price') * F('stock_quantity'),
        output_field=DecimalField(max_digits=22, decimal_places=3),
    )
    inventory_cost = ExpressionWrapper(
        F('cost_price') * F('stock_quantity'),
        output_field=DecimalField(max_digits=22, decimal_places=3),
    )
    totals = items.aggregate(
        total_items=Count('id'),
        active_items=Count('id', filter=models.Q(is_active=True)),
        low_stock=Count('id', filter=models.Q(stock_quantity__gt=0, stock_quantity__lt=10)),
        out_of_stock=Count('id', filter=models.Q(stock_quantity__lte=0)),
        stock_value=Sum(inventory_value),
        stock_cost=Sum(inventory_cost),
    )
    today = timezone.localdate()
    subscription = getattr(shop, 'subscription', None) if shop else None
    open_tickets = SupportTicket.objects.filter(shop=shop).exclude(status__in=['resolved', 'closed']).count() if shop else 0
    stats = {
        **totals,
        'stock_value': totals['stock_value'] or Decimal('0'),
        'stock_cost': totals['stock_cost'] or Decimal('0'),
        'potential_profit': (totals['stock_value'] or Decimal('0')) - (totals['stock_cost'] or Decimal('0')),
        'items_added_today': items.filter(created_at__date=today).count(),
        'stock_health': round(((totals['total_items'] - totals['out_of_stock']) / totals['total_items']) * 100) if totals['total_items'] else 0,
        'open_tickets': open_tickets,
    }
    
    return render(request, 'pos/owner_dashboard.html', {
        'shop': shop,
        'recent_items': recent_items,
        'stats': stats,
        'subscription': subscription,
    })


from django.http import JsonResponse
import json

@login_required
def api_search_items(request):
    shop = getattr(request, 'shop', None)
    if not shop:
        shop = Shop.objects.filter(is_active=True).first()
    
    query = request.GET.get('q', '').strip()
    items = Item.objects.filter(shop=shop, is_active=True)
    if query:
        items = items.filter(
            models.Q(name__icontains=query) | 
            models.Q(code__icontains=query) | 
            models.Q(barcode__icontains=query)
        )
    
    data = []
    for item in items[:20]:
        data.append({
            'id': item.id,
            'code': item.code or f"ITM-{item.id}",
            'name': item.name,
            'hsn': '',
            'batch': '',
            'mrp': float(item.price),
            'rate': float(item.price),
            'stock': float(item.stock_quantity),
            'cgst': 9,
            'sgst': 9,
            'igst': 0,
            'cess': 0
        })
    return JsonResponse({'items': data})

@login_required
def api_search_customers(request):
    shop = getattr(request, 'shop', None)
    if not shop:
        shop = Shop.objects.filter(is_active=True).first()
        
    customers = Customer.objects.filter(shop=shop)
    data = [{'id': c.id, 'name': c.name, 'mobile': c.mobile} for c in customers]
    return JsonResponse({'customers': data})

@login_required
def api_save_invoice(request):
    if request.method != 'POST':
        return JsonResponse({'error': 'Invalid request method'}, status=405)
        
    shop = getattr(request, 'shop', None)
    if not shop:
        shop = Shop.objects.filter(is_active=True).first()
        
    try:
        data = json.loads(request.body)
        
        from .models import Customer, Invoice, InvoiceItem
        
        customer_id = data.get('customer_id')
        customer = Customer.objects.filter(id=customer_id, shop=shop).first() if customer_id else None
        
        payment_mode = data.get('payment_mode', 'cash')
        gross_amount = data.get('gross_amount', 0)
        discount_amount = data.get('discount_amount', 0)
        other_charges = data.get('other_charges', 0)
        total_tax = data.get('total_tax', 0)
        round_off = data.get('round_off', 0)
        net_amount = data.get('net_amount', 0)
        
        invoice = Invoice.objects.create(
            shop=shop,
            customer=customer,
            payment_mode=payment_mode,
            gross_amount=gross_amount,
            discount_amount=discount_amount,
            other_charges=other_charges,
            total_tax=total_tax,
            round_off=round_off,
            net_amount=net_amount
        )
        
        items_data = data.get('items', [])
        for itm in items_data:
            db_item = Item.objects.get(id=itm['id'], shop=shop)
            qty = Decimal(str(itm.get('qty', 1)))
            
            InvoiceItem.objects.create(
                invoice=invoice,
                item=db_item,
                quantity=qty,
                rate=itm.get('rate', 0),
                discount_percent=itm.get('disc', 0),
                taxable_amount=itm.get('taxable', 0),
                cgst_amount=itm.get('cgst_amt', 0),
                sgst_amount=itm.get('sgst_amt', 0),
                igst_amount=itm.get('igst_amt', 0),
                cess_amount=itm.get('cess_amt', 0),
                total_amount=itm.get('row_total', 0)
            )
            
            db_item.stock_quantity -= qty
            db_item.save()
            
        return JsonResponse({'success': True, 'invoice_id': invoice.id, 'invoice_number': invoice.invoice_number})
        
    except Exception as e:
        return JsonResponse({'error': str(e)}, status=400)


def developer_required(view_func):
    """Restrict developer console pages to superusers."""
    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect(f"/dev/login/?next={request.path}")
        if not request.user.is_superuser:
            messages.error(request, 'Developer dashboard access is restricted.')
            return redirect('pos_view')
        return view_func(request, *args, **kwargs)
    return wrapper


def dev_login(request):
    if request.user.is_authenticated and request.user.is_superuser:
        return redirect('support_dashboard')
    if request.user.is_authenticated:
        messages.error(request, 'Developer dashboard access is restricted.')
        return redirect('pos_view')

    next_url = request.GET.get('next') or request.POST.get('next') or '/dev/'
    if not next_url.startswith('/') or next_url.startswith('//'):
        next_url = '/dev/'
    if request.method == 'POST':
        user = authenticate(
            request,
            username=request.POST.get('username', '').strip(),
            password=request.POST.get('password', ''),
        )
        if user is not None and user.is_superuser:
            login(request, user)
            return redirect(next_url)
        messages.error(request, 'Invalid developer credentials.')
    return render(request, 'dev/dev_login.html', {'next': next_url})


@developer_required
def support_dashboard(request):
    return render(request, 'dev/dashboard.html', _ctx(
        'dashboard', 'Developer Dashboard',
        recent_notifications=Notification.objects.all()[:5],
        recent_tickets=SupportTicket.objects.select_related('shop').all()[:5],
    ))

def _ctx(section,title,rows=None,**extra):
    d={'section':section,'page_title':title,'rows':rows or [],'total_shops':Shop.objects.count(),'active_shops':Shop.objects.filter(is_active=True).count(),'active_subscriptions':ShopSubscription.objects.filter(status='active').count(),'open_tickets':SupportTicket.objects.filter(status='open').count(),'unread_notifications':Notification.objects.filter(is_read=False).count()}
    d.update(extra)
    return d

@developer_required
def dev_shops(request):
    if request.method == 'POST':
        action = request.POST.get('action')
        
        if action == 'add_shop':
            name = request.POST.get('name')
            username = request.POST.get('username')
            password = request.POST.get('password')
            email = request.POST.get('email', '')
            mobile = request.POST.get('mobile', '')
            gstin = request.POST.get('gstin', '')
            plan_id = request.POST.get('plan_id')
            
            from pos.models import ShopMembership
            user, created = User.objects.get_or_create(username=username, defaults={'email': email})
            if created:
                user.set_password(password)
                user.save()
            
            shop = Shop.objects.create(name=name, owner=user, mobile=mobile, gstin=gstin)
            ShopMembership.objects.create(user=user, shop=shop, role='owner')
            
            if plan_id:
                plan = SubscriptionPlan.objects.get(id=plan_id)
                ShopSubscription.objects.create(
                    shop=shop, plan=plan, status='active',
                    start_date=timezone.now().date(),
                    expiry_date=timezone.now().date() + timedelta(days=plan.duration_days),
                    amount_paid=plan.price
                )
            
            messages.success(request, f'Shop {shop.name} added successfully.')
            return redirect('dev_shops')
        else:
            shop = get_object_or_404(Shop, id=request.POST.get('shop_id'))
            if action == 'delete':
                shop.delete()
                messages.success(request, 'Shop deleted.')
            else:
                shop.is_active = action == 'activate'
                shop.save(update_fields=['is_active', 'updated_at'])
                messages.success(request, f"Shop {'activated' if shop.is_active else 'suspended'}.")
            return redirect('dev_shops')
            
    plans = SubscriptionPlan.objects.all()
    return render(request, 'dev/dashboard.html', _ctx(
        'shops', 'Shops', Shop.objects.select_related('owner').all(),
        plans=plans
    ))

@developer_required
def dev_shop_detail(request,shop_id): return render(request,'dev/dashboard.html',_ctx('shops','Shop Details',[get_object_or_404(Shop,id=shop_id)]))

@developer_required
def dev_users(request): return render(request,'dev/dashboard.html',_ctx('users','Users',User.objects.order_by('username')))

@developer_required
def dev_subscriptions(request): return render(request,'dev/dashboard.html',_ctx('subscriptions','Subscriptions',ShopSubscription.objects.select_related('shop','plan').all()))
@developer_required
def dev_payments(request):
 rows=ShopSubscription.objects.select_related('shop','plan').order_by('-updated_at'); return render(request,'dev/dashboard.html',_ctx('payments','Payments',rows,total_revenue=rows.aggregate(x=Sum('amount_paid'))['x'] or 0))
@developer_required
def dev_tickets(request): return render(request,'dev/dashboard.html',_ctx('tickets','Support Tickets',SupportTicket.objects.select_related('shop').all()))
@developer_required
def dev_ticket_detail(request,ticket_id):
 ticket=get_object_or_404(SupportTicket,id=ticket_id)
 if request.method=='POST' and request.POST.get('message'): TicketReply.objects.create(ticket=ticket,author=request.user,message=request.POST['message']); return redirect('dev_ticket_detail',ticket_id=ticket.id)
 return render(request,'dev/dashboard.html',_ctx('tickets',f'Ticket {ticket.ticket_number}',[ticket],ticket=ticket,replies=ticket.replies.all()))
@developer_required
def dev_notifications(request):
 if request.method=='POST': Notification.objects.filter(is_read=False).update(is_read=True); return redirect('dev_notifications')
 return render(request,'dev/dashboard.html',_ctx('notifications','Notifications',Notification.objects.all()))
@developer_required
def dev_analytics(request): return render(request,'dev/dashboard.html',_ctx('analytics','Analytics',Shop.objects.annotate(member_count=Count('members'))))
@developer_required
def dev_logs(request): return render(request,'dev/dashboard.html',_ctx('logs','System Logs',SystemLog.objects.all()[:200]))
@developer_required
def dev_backups(request):
 if request.method=='POST': SystemLog.objects.create(level='info',source='dashboard',message='Manual backup requested'); messages.success(request,'Backup requested.'); return redirect('dev_backups')
 return render(request,'dev/dashboard.html',_ctx('backups','Backups',SystemLog.objects.filter(source='dashboard')))
@developer_required
def dev_settings(request): return render(request,'dev/dashboard.html',_ctx('settings','Settings'))
@developer_required
def dev_security(request): return render(request,'dev/dashboard.html',_ctx('security','Security',SystemLog.objects.filter(level__in=['warning','error','critical'])))
