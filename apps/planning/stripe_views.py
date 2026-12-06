from .payment_emails import payment_received_body
"""Stripe Checkout (hosted) and signed, idempotent webhook settlement."""
from decimal import Decimal
import logging
import stripe
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core import signing
from django.views.decorators.http import require_http_methods
from django.db import transaction
from django.http import HttpResponse, HttpResponseBadRequest, HttpResponseRedirect
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST, require_GET
from django.views.decorators.cache import never_cache
from django.utils.http import urlencode
from .models import CourseApplication, RegistrationPayment, RegistrationPaymentEvent, StripeCheckoutAttempt
from .notifications import notify_after_commit

logger = logging.getLogger(__name__)

def guest_payment_signer():
    return signing.TimestampSigner(salt='mhav-guest-payment-v1')


@require_http_methods(['GET', 'POST'])
def guest_checkout(request, token):
    try:
        pk = int(guest_payment_signer().unsign(token, max_age=14 * 86400))
    except (signing.BadSignature, signing.SignatureExpired, ValueError):
        return HttpResponseBadRequest('Deze betaallink is ongeldig of verlopen. Vraag een nieuwe link aan bij MHAV.')
    application = get_object_or_404(CourseApplication, pk=pk)
    if request.method == 'GET':
        payment = getattr(application, 'payment', None)
        if payment and payment.status == RegistrationPayment.Status.PAID:
            return redirect(reverse('planning:stripe_result') + '?' + urlencode({'token': signing.Signer(salt='mhav-payment-result-v2').sign(str(pk))}))
        if not payment or payment.status != RegistrationPayment.Status.PENDING or payment.cancelled_at or not payment.amount_due:
            return HttpResponse('Deze betaling is niet (meer) beschikbaar.')
        from django.shortcuts import render
        return render(request, 'planning/guest_payment.html', {'application': application, 'payment': payment, 'token': token})
    return _start_checkout(request, application, redirect_target='website:application_thanks')


@login_required
@require_POST
def checkout(request, pk):
    application = get_object_or_404(CourseApplication, pk=pk, user=request.user)
    return _start_checkout(request, application)


def _start_checkout(request, application, redirect_target='accounts:dashboard'):
    if not getattr(settings, 'STRIPE_SECRET_KEY', ''):
        messages.error(request, 'Online betalen is nog niet beschikbaar.')
        return redirect(redirect_target)
    result_url = request.build_absolute_uri(reverse('planning:stripe_result'))
    with transaction.atomic():
        application = get_object_or_404(CourseApplication.objects.select_for_update(), pk=application.pk)
        if application.status != CourseApplication.Status.PROCESSED or not application.linked_enrollment_id:
            return HttpResponseBadRequest('Geen definitieve plaatsing.')
        payment = get_object_or_404(RegistrationPayment.objects.select_for_update(), application=application)
        if payment.status != RegistrationPayment.Status.PENDING or payment.cancelled_at or not payment.amount_due or payment.amount_due <= 0:
            return redirect(result_url + '?' + urlencode({'token': signing.Signer(salt='mhav-payment-result-v2').sign(str(application.pk))}))
        cents = int(payment.amount_due * 100)
        attempts = list(payment.stripe_attempts.all())
        generation = len(attempts)
        # Stable token and parameters for retries of the same creation request.
        result_token = signing.Signer(salt='mhav-payment-result-v2').sign(str(application.pk))
        result_link = result_url + '?' + urlencode({'token': result_token})
        stripe.api_key = settings.STRIPE_SECRET_KEY
        try:
            sessions = [(a, stripe.checkout.Session.retrieve(a.session_id)) for a in attempts]
            for a, existing in sessions:
                if existing.get('payment_status') == 'paid':
                    settle_session(existing)
                    return redirect(result_link)
            # Never create a second session while any prior session can still settle.
            active = [(a, x) for a, x in sessions if x.get('status') != 'expired']
            if active:
                if len(active) == 1:
                    a, existing = active[0]
                    if existing.get('status') == 'open' and a.amount_cents == cents and existing.get('url'):
                        return HttpResponseRedirect(existing.url)
                return redirect(result_link)
        except stripe.StripeError:
            logger.exception('Could not verify existing checkout for payment %s', payment.pk)
            return HttpResponse('Betalingsstatus kan niet worden gecontroleerd. Betaal niet opnieuw.', status=503)
        stripe.api_key = settings.STRIPE_SECRET_KEY
        try:
            session = stripe.checkout.Session.create(
                mode='payment',
                client_reference_id=str(payment.pk),
                customer_email=application.email,
                line_items=[{'price_data': {'currency': 'eur', 'unit_amount': cents, 'product_data': {'name': f'MHAV cursus - {payment.reference}'}}, 'quantity': 1}],
                success_url=result_url + '?' + urlencode({'status': 'success', 'token': result_token}) + '&session_id={CHECKOUT_SESSION_ID}',
                cancel_url=result_url + '?' + urlencode({'status': 'cancel', 'token': result_token}),
                metadata={'payment_id': str(payment.pk), 'reference': payment.reference},
                idempotency_key=f'mhav-checkout-v2-{payment.pk}-{generation}',
            )
        except stripe.StripeError:
            logger.exception('Stripe checkout creation failed for payment %s', payment.pk)
            messages.error(request, 'Betalen is tijdelijk niet beschikbaar. Probeer het later opnieuw.')
            return redirect(redirect_target)
        StripeCheckoutAttempt.objects.create(payment=payment, session_id=session.id, amount_cents=cents)
    return HttpResponseRedirect(session.url)

@never_cache
@require_GET
def result(request):
    try:
        token = request.GET.get('token', '')
        try:
            pk = int(signing.Signer(salt='mhav-payment-result-v2').unsign(token))
        except signing.BadSignature:
            pk = int(signing.TimestampSigner(salt='mhav-payment-result-v1').unsign(token, max_age=14 * 86400))
    except (signing.BadSignature, ValueError):
        return render(request, 'planning/payment_result.html', {'state': 'unknown'})
    payment = get_object_or_404(RegistrationPayment.objects.select_related(
        'application__linked_enrollment__group__season', 'application__course'), application_id=pk)
    if payment.status == RegistrationPayment.Status.PENDING and getattr(settings, 'STRIPE_SECRET_KEY', ''):
        stripe.api_key = settings.STRIPE_SECRET_KEY
        try:
            for attempt in payment.stripe_attempts.all():
                session = stripe.checkout.Session.retrieve(attempt.session_id)
                if session.get('payment_status') == 'paid':
                    settle_session(session)
            payment.refresh_from_db()
        except stripe.StripeError:
            logger.exception('Could not reconcile payment %s', payment.pk)
    application = payment.application
    group = application.linked_enrollment.group if application.linked_enrollment_id else None
    if payment.cancelled_at or payment.status == RegistrationPayment.Status.REFUNDED:
        state = 'unavailable'
    elif payment.status == RegistrationPayment.Status.PAID and group:
        state = 'paid'
    elif request.GET.get('status') == 'cancel':
        state = 'cancel'
    else:
        state = 'pending'
    response = render(request, 'planning/payment_result.html', {
        'state': state, 'payment': payment, 'application': application, 'group': group,
        'retry_token': guest_payment_signer().sign(str(pk)) if state == 'cancel' else '',
    })
    response['Referrer-Policy'] = 'no-referrer'
    return response

@csrf_exempt
@require_POST
def webhook(request):
    secret = getattr(settings, 'STRIPE_WEBHOOK_SECRET', '')
    if not secret:
        return HttpResponse('Webhook niet geconfigureerd', status=503)
    try:
        event = stripe.Webhook.construct_event(request.body, request.headers.get('Stripe-Signature', ''), secret)
    except (ValueError, stripe.SignatureVerificationError):
        return HttpResponseBadRequest('Ongeldige handtekening')
    if event['type'] not in ('checkout.session.completed', 'checkout.session.async_payment_succeeded'):
        return HttpResponse(status=200)
    session = event['data']['object']
    if session.get('payment_status') != 'paid':
        return HttpResponse(status=200)
    return settle_session(session)

def settle_session(session):
    if session.get("payment_status") != "paid":
        return HttpResponse(status=200)
    with transaction.atomic():
        attempt = StripeCheckoutAttempt.objects.filter(session_id=session.get('id')).first()
        if not attempt:
            logger.error('Unknown Stripe checkout session %s', session.get('id'))
            return HttpResponse(status=200)
        payment = RegistrationPayment.objects.select_for_update().get(pk=attempt.payment_id)
        attempt = StripeCheckoutAttempt.objects.select_for_update().get(pk=attempt.pk)
        if session.get('mode') != 'payment' or str(session.get('client_reference_id')) != str(payment.pk) or session.get('currency', '').lower() != attempt.currency or session.get('amount_total') != attempt.amount_cents:
            logger.error('Stripe payment verification mismatch: %s', attempt.session_id)
            return HttpResponse(status=200)
        intent = session.get('payment_intent') or ''
        if attempt.completed_at and payment.status == RegistrationPayment.Status.PAID:
            return HttpResponse(status=200)
        if payment.status != RegistrationPayment.Status.PENDING or payment.cancelled_at or payment.amount_due is None or int(payment.amount_due * 100) != attempt.amount_cents:
            logger.error('Paid Stripe session %s needs reconciliation: local payment already settled or amount changed', attempt.session_id)
            RegistrationPaymentEvent.objects.get_or_create(payment=payment, action='stripe_reconcile', note=f'Stripe sessie {attempt.session_id} betaald; controleer handmatig op mogelijke dubbele betaling.')
            return HttpResponse(status=200)
        payment.status = RegistrationPayment.Status.PAID
        payment.method = RegistrationPayment.Method.ONLINE
        payment.paid_at = timezone.now()
        payment.note = f'Stripe Checkout {attempt.session_id}'
        payment.save(update_fields=['status', 'method', 'paid_at', 'note', 'updated_at'])
        attempt.payment_intent_id = str(intent)
        attempt.completed_at = timezone.now()
        attempt.save(update_fields=['payment_intent_id', 'completed_at'])
        RegistrationPaymentEvent.objects.create(payment=payment, action='stripe_paid', note=f'Gecontroleerde Stripe betaling: {attempt.session_id}', old_status='pending', new_status='paid')
        notify_after_commit('MHAV - Je cursusplaats is bevestigd', payment_received_body(payment), [payment.application.email])
    return HttpResponse(status=200)
