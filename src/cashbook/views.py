"""Cash-book UI: accounts, vouchers, transfers, reconciliation and periods."""
from urllib.parse import urlencode
from uuid import UUID

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db.models import Exists, OuterRef
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods, require_safe

from . import access, forms, selectors, services
from .models import MAX_YEAR, MIN_YEAR, CashAccount, CashEntry, CashReconciliation, CashTransfer

PAGE_SIZE = 25
YEAR_LENGTH = 4
MAX_SUBMISSION_ID_LENGTH = 64


def _format_money(cents):
    return selectors.money(cents)


def _optional_uuid(raw):
    if not isinstance(raw, str) or not raw.strip() or len(raw) > MAX_SUBMISSION_ID_LENGTH:
        return None
    try:
        return UUID(raw.strip())
    except (ValueError, TypeError, AttributeError):
        return None


@never_cache
@require_safe
def index(request):
    granted = access.require(request)
    accounts, overflow = selectors.accounts_overview()
    page = Paginator(accounts, PAGE_SIZE).get_page(request.GET.get("account_page"))
    if overflow:
        total_book = "unbekannt"
        discrepancy_count = unreconciled_count = active_count = "unbekannt"
        total_book_hint = "Mehr als 100 Konten: unvollständig/unbekannt"
    else:
        total_book = _format_money(sum(account.book_cents for account in accounts))
        discrepancy_count = sum(
            1 for account in accounts
            if account.reconciliation_outdated or account.difference_cents not in (None, 0)
        )
        unreconciled_count = sum(1 for account in accounts if account.reconciliation is None)
        active_count = sum(1 for account in accounts if account.is_active)
        total_book_hint = "Summe der dokumentierten Kassenkonten"
    return render(request, "cashbook/index.html", {
        "page": page,
        "accounts_overflow": overflow,
        "can_manage": access.MANAGE in granted,
        "can_export": access.can_export(request),
        "total_book": total_book,
        "total_book_hint": total_book_hint,
        "discrepancy_count": discrepancy_count,
        "unreconciled_count": unreconciled_count,
        "active_count": active_count,
        "current_year": timezone.localdate().year,
    })


@never_cache
@csrf_protect
@sensitive_post_parameters()
@require_http_methods(["GET", "POST"])
def account_create(request):
    access.require(request, manage=True)
    form = forms.AccountForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            account = services.create_account(request, services.AccountData(
                name=data["name"], kind=data["kind"], description=data["description"],
                opening_on=data["opening_on"], opening_cents=data["opening"],
                submission_id=data["submission_id"], opening_reference=data["opening_reference"],
            ))
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(request, f"Kassenkonto „{account.name}“ angelegt.")
            return redirect("cashbook:account_detail", account_id=account.pk)
    return render(request, "cashbook/account_form.html", {
        "form": form, "create": True,
    }, status=400 if request.method == "POST" else 200)


@never_cache
@csrf_protect
@sensitive_post_parameters()
@require_http_methods(["GET", "POST"])
def account_edit(request, account_id):
    access.require(request, manage=True)
    account = get_object_or_404(CashAccount, pk=account_id)
    initial = {"expected": account.revision, "name": account.name,
               "description": account.description, "is_active": account.is_active}
    form = forms.AccountEditForm(request.POST if request.method == "POST" else None, initial=initial)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            account = services.update_account(request, account, services.AccountUpdate(
                expected=data["expected"], name=data["name"],
                description=data["description"], is_active=data["is_active"],
            ))
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(request, "Kassenkonto gespeichert.")
            return redirect("cashbook:account_detail", account_id=account.pk)
    return render(request, "cashbook/account_form.html", {
        "form": form, "account": account,
        "opening_label": _format_money(account.opening_cents),
        "opening_reference": account.opening_reference,
        "create": False,
    }, status=400 if request.method == "POST" else 200)


def _parse_year(raw):
    if raw in ("", None):
        return timezone.localdate().year, ""
    text = str(raw)
    if not text.isascii() or not text.isdecimal() or len(text) != YEAR_LENGTH:
        return timezone.localdate().year, "Bitte ein gültiges Jahr angeben."
    year = int(text)
    if not MIN_YEAR <= year <= MAX_YEAR:
        return timezone.localdate().year, "Bitte ein gültiges Jahr angeben."
    return year, ""


@never_cache
@require_safe
def account_detail(request, account_id):
    granted = access.require(request)
    account = get_object_or_404(CashAccount, pk=account_id)
    year, error = _parse_year(request.GET.get("jahr"))
    try:
        accounts = selectors.period_summary(year, account_ids=[account.pk])
        summary = accounts[0].summary if accounts else None
    except ValueError as exc:
        summary, error = None, str(exc)
    entries = CashEntry.objects.filter(account=account).select_related(
        "payment", "refund", "transfer__from_account", "transfer__to_account",
        "reversal_of", "corrects",
    ).annotate(
        is_reversed=Exists(CashEntry.objects.filter(reversal_of=OuterRef("pk"))),
        has_replacement=Exists(CashEntry.objects.filter(corrects=OuterRef("pk"))),
        transfer_is_reversed=Exists(CashTransfer.objects.filter(reversal_of=OuterRef("transfer"))),
    )
    entries = entries.filter(booking_date__year=year) if not error else entries.none()
    entries = selectors.order_entries(entries)
    page = Paginator(entries, PAGE_SIZE).get_page(request.GET.get("page"))
    rows, current_balance = selectors.running_page(account, page)
    reconciliations = selectors.annotate_reconciliation_status(
        selectors.annotate_reconciliation_current_book(
            CashReconciliation.objects.filter(account=account).select_related("actor")
        ).order_by("-as_of_date", "-created_at", "-pk")[:10]
    )
    query = urlencode({"jahr": year})
    opening_hint = f"Zum 01.01.{year}"
    if summary and summary["opening_initial_cents"]:
        opening_hint += f" + Eröffnung {summary['opening_initial_label']}"
    return render(request, "cashbook/account_detail.html", {
        "account": account, "year": year, "error": error,
        "summary": summary, "opening_hint": opening_hint, "closing_title": f"Endbestand {year}",
        "page": page, "rows": rows,
        "current_balance": _format_money(current_balance),
        "can_manage": access.MANAGE in granted,
        "reconciliations": reconciliations,
        "audit": selectors.audit_entries(account),
        "query_params": query,
        "current_year": timezone.localdate().year,
    }, status=400 if error else 200)


@never_cache
@csrf_protect
@sensitive_post_parameters()
@require_http_methods(["GET", "POST"])
def entry_create(request, account_id):
    access.require(request, manage=True)
    account = get_object_or_404(CashAccount, pk=account_id)
    extra_payment = extra_refund = None
    if request.method == "POST":
        submitted_id = _optional_uuid(request.POST.get("submission_id"))
        existing = (CashEntry.objects.filter(submission_id=submitted_id).first()
                    if submitted_id is not None else None)
        if existing:
            extra_payment, extra_refund = existing.payment_id, existing.refund_id
    form = forms.EntryForm(
        request.POST if request.method == "POST" else None,
        payments=selectors.available_payments_queryset(
            [extra_payment] if extra_payment else (),
        ),
        refunds=selectors.available_refunds_queryset(
            [extra_refund] if extra_refund else (),
        ),
    )
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            entry = services.book_entry(request, account, services.EntryData(
                booking_date=data["booking_date"], amount_cents=data["amount"],
                direction=data["direction"], category=data["category"], reference=data["reference"],
                purpose=data["purpose"], counterparty=data["counterparty"], reason=data["reason"],
                submission_id=data["submission_id"], payment=data.get("payment"), refund=data.get("refund"),
            ))
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(request, f"Beleg {entry.voucher_number} gespeichert.")
            return redirect(reverse("cashbook:account_detail", kwargs={"account_id": account.pk})
                            + f"?jahr={entry.booking_date.year}")
    return render(request, "cashbook/entry_form.html", {
        "account": account, "form": form,
    }, status=400 if request.method == "POST" else 200)


def _entry_for_account(account_id, entry_id):
    entry = get_object_or_404(
        CashEntry.objects.select_related("account", "reversal_of", "corrects", "payment", "refund", "transfer"),
        pk=entry_id, account_id=account_id,
    )
    entry.amount_label = _format_money(entry.amount_cents)
    return entry


@never_cache
@csrf_protect
@sensitive_post_parameters()
@require_http_methods(["GET", "POST"])
def entry_reverse(request, account_id, entry_id):
    access.require(request, manage=True)
    entry = _entry_for_account(account_id, entry_id)
    form = forms.ReverseForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            reversal = services.reverse_entry(request, entry, services.ReverseData(
                booking_date=data["booking_date"], reason=data["reason"],
                submission_id=data["submission_id"],
            ))
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(request, f"Beleg {entry.voucher_number} storniert mit Beleg {reversal.voucher_number}.")
            return redirect(reverse("cashbook:account_detail", kwargs={"account_id": entry.account_id})
                            + f"?jahr={reversal.booking_date.year}")
    return render(request, "cashbook/reverse_form.html", {
        "form": form, "account": entry.account, "entry": entry, "transfer": None,
        "title": f"Beleg {entry.voucher_number} stornieren",
    }, status=400 if request.method == "POST" else 200)


@never_cache
@csrf_protect
@sensitive_post_parameters()
@require_http_methods(["GET", "POST"])
def entry_correct(request, account_id, entry_id):
    access.require(request, manage=True)
    entry = _entry_for_account(account_id, entry_id)
    form = forms.CorrectionForm(
        request.POST if request.method == "POST" else None, entry=entry,
    )
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            replacement, reversal = services.correct_entry(request, entry, services.CorrectionData(
                booking_date=data["booking_date"], amount_cents=data["amount"],
                direction=data["direction"], category=data["category"], reference=data["reference"],
                purpose=data["purpose"], counterparty=data["counterparty"], reason=data["reason"],
                submission_id=data["submission_id"],
            ))
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(
                request,
                f"Beleg {entry.voucher_number} korrigiert: Storno {reversal.voucher_number}, "
                f"neuer Beleg {replacement.voucher_number}.",
            )
            return redirect(reverse("cashbook:account_detail", kwargs={"account_id": entry.account_id})
                            + f"?jahr={replacement.booking_date.year}")
    return render(request, "cashbook/entry_form.html", {
        "account": entry.account, "form": form, "correcting": entry,
        "title": f"Beleg {entry.voucher_number} korrigieren",
    }, status=400 if request.method == "POST" else 200)


@never_cache
@csrf_protect
@sensitive_post_parameters()
@require_http_methods(["GET", "POST"])
def transfer_create(request):
    access.require(request, manage=True)
    extra_account_ids = []
    if request.method == "POST":
        submitted_id = _optional_uuid(request.POST.get("submission_id"))
        existing = (CashTransfer.objects.filter(submission_id=submitted_id).first()
                    if submitted_id is not None else None)
        if existing:
            extra_account_ids = [existing.from_account_id, existing.to_account_id]
    form = forms.TransferForm(
        request.POST if request.method == "POST" else None,
        extra_account_ids=extra_account_ids,
    )
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            transfer = services.create_transfer(request, services.TransferData(
                from_account=data["from_account"], to_account=data["to_account"],
                booking_date=data["booking_date"], amount_cents=data["amount"],
                reference=data["reference"], purpose=data["purpose"],
                submission_id=data["submission_id"],
            ))
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(request, "Umbuchung gespeichert.")
            return redirect(reverse("cashbook:account_detail", kwargs={"account_id": transfer.from_account_id})
                            + f"?jahr={transfer.booking_date.year}")
    return render(request, "cashbook/transfer_form.html", {
        "form": form,
        "account_overflow": getattr(form, "account_overflow", False),
    }, status=400 if request.method == "POST" and form.errors else 200)


@never_cache
@csrf_protect
@sensitive_post_parameters()
@require_http_methods(["GET", "POST"])
def transfer_reverse(request, transfer_id):
    access.require(request, manage=True)
    transfer = get_object_or_404(
        CashTransfer.objects.select_related("from_account", "to_account"), pk=transfer_id,
    )
    transfer.amount_label = _format_money(transfer.amount_cents)
    form = forms.ReverseForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            reversal = services.reverse_transfer(request, transfer, services.ReverseData(
                booking_date=data["booking_date"], reason=data["reason"],
                submission_id=data["submission_id"],
            ))
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(request, "Umbuchung storniert.")
            return redirect(reverse("cashbook:account_detail", kwargs={"account_id": reversal.from_account_id})
                            + f"?jahr={reversal.booking_date.year}")
    return render(request, "cashbook/reverse_form.html", {
        "form": form, "account": transfer.from_account, "entry": None, "transfer": transfer,
        "title": "Umbuchung stornieren",
    }, status=400 if request.method == "POST" else 200)


@never_cache
@csrf_protect
@sensitive_post_parameters()
@require_http_methods(["GET", "POST"])
def reconcile(request, account_id):
    access.require(request, manage=True)
    account = get_object_or_404(CashAccount, pk=account_id)
    form = forms.ReconcileForm(request.POST if request.method == "POST" else None)
    current_book = None
    balance_error = ""
    if request.method == "GET":
        try:
            current_book = _format_money(selectors.account_balance(account))
        except ValueError as exc:
            balance_error = str(exc)
    outcome = None
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            reconciliation = services.record_reconciliation(request, account, services.ReconciliationData(
                as_of_date=data["as_of_date"], actual_cents=data["actual"],
                note=data["note"], submission_id=data["submission_id"],
            ))
        except (ValidationError, ValueError) as error:
            form.add_error(None, error)
        else:
            outcome = {
                "book": _format_money(reconciliation.book_balance_cents),
                "actual": _format_money(reconciliation.actual_balance_cents),
                "difference": _format_money(reconciliation.difference_cents),
            }
            messages.success(request, "Kassenabgleich dokumentiert.")
    return render(request, "cashbook/reconcile.html", {
        "account": account, "form": form, "current_book": current_book,
        "balance_error": balance_error, "outcome": outcome,
    }, status=400 if request.method == "POST" and form.errors else 200)


def _close_preview(account, year):
    try:
        return selectors.close_preview(account, year), ""
    except (ValueError, TypeError):
        return None, "Jahr oder Bestand konnte nicht geprüft werden."


def _set_form_hidden(form, values):
    if not form.is_bound:
        form.initial.update(values)
        return
    data = form.data.copy()
    for key, value in values.items():
        data[key] = "" if value is None else str(value)
    form.data = data


@never_cache
@csrf_protect
@sensitive_post_parameters()
@require_http_methods(["GET", "POST"])
def period_close(request, account_id):
    access.require(request, manage=True)
    account = get_object_or_404(CashAccount, pk=account_id)
    initial_year, _ = _parse_year(request.GET.get("jahr"))
    initial = {"year": initial_year}
    initial_preview, preview_error = _close_preview(account, initial_year)
    if initial_preview:
        initial.update({
            "preview_token": initial_preview["token"],
            "expected_balance_cents": initial_preview["closing_cents"],
        })
    form = forms.PeriodForm(request.POST if request.method == "POST" else None, initial=initial)
    preview = initial_preview
    if request.method == "POST":
        if form.is_valid():
            data = form.cleaned_data
            year = data["year"]
            preview, preview_error = _close_preview(account, year)
            try:
                services.close_period(request, account, services.PeriodData(
                    year=year, reason=data["reason"], submission_id=data["submission_id"],
                    preview_token=data["preview_token"],
                    expected_balance_cents=data["expected_balance_cents"],
                ))
            except ValidationError as error:
                form.add_error(None, error)
                preview, preview_error = _close_preview(account, year)
                if preview:
                    _set_form_hidden(form, {
                        "preview_token": preview["token"],
                        "expected_balance_cents": preview["closing_cents"],
                    })
            else:
                messages.success(request, f"Zeitraum {data['year']} abgeschlossen.")
                return redirect(reverse("cashbook:account_detail", kwargs={"account_id": account.pk})
                                + f"?jahr={data['year']}")
        else:
            year = initial_year
            preview, preview_error = _close_preview(account, year)
    return render(request, "cashbook/period_form.html", {
        "account": account, "form": form, "mode": "close", "preview": preview,
        "preview_error": preview_error,
    }, status=400 if request.method == "POST" and form.errors else 200)


@never_cache
@csrf_protect
@sensitive_post_parameters()
@require_http_methods(["GET", "POST"])
def period_reopen(request, account_id):
    access.require(request, manage=True)
    account = get_object_or_404(CashAccount, pk=account_id)
    initial_year, _ = _parse_year(request.GET.get("jahr"))
    current = selectors.period_states(account).get(initial_year)
    if current is not None:
        current.balance_label = _format_money(current.balance_cents) if current.balance_cents is not None else "—"
    initial = {"year": initial_year}
    if current is not None and current.kind == "close":
        initial["expected_close_event"] = current.pk
    form = forms.PeriodForm(request.POST if request.method == "POST" else None, initial=initial)
    current_close = current if current is not None and current.kind == "close" else None
    if request.method == "POST":
        if form.is_valid():
            data = form.cleaned_data
            try:
                services.reopen_period(request, account, services.PeriodData(
                    year=data["year"], reason=data["reason"],
                    submission_id=data["submission_id"],
                    expected_close_event=data["expected_close_event"],
                ))
            except ValidationError as error:
                form.add_error(None, error)
                latest = selectors.period_states(account).get(data["year"])
                if latest is not None:
                    latest.balance_label = (_format_money(latest.balance_cents)
                                            if latest.balance_cents is not None else "—")
                current_close = latest if latest is not None and latest.kind == "close" else None
                _set_form_hidden(form, {
                    "expected_close_event": current_close.pk if current_close else None,
                })
            else:
                messages.success(request, f"Zeitraum {data['year']} wiedereröffnet.")
                return redirect(reverse("cashbook:account_detail", kwargs={"account_id": account.pk})
                                + f"?jahr={data['year']}")
        else:
            current_close = current if current is not None and current.kind == "close" else None
    return render(request, "cashbook/period_form.html", {
        "account": account, "form": form, "mode": "reopen",
        "current_close_event": current_close,
    }, status=400 if request.method == "POST" and form.errors else 200)


@never_cache
@require_safe
def annual_report(request):
    access.require(request)
    year, error = _parse_year(request.GET.get("jahr"))
    report = None
    if not error:
        try:
            report = selectors.annual_report(year)
        except ValueError as exc:
            error = str(exc)
    return render(request, "cashbook/annual_report.html", {
        "year": year, "error": error, "report": report,
        "can_export": access.can_export(request),
    }, status=400 if error else 200)
