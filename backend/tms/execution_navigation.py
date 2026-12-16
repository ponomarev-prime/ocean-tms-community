from tms.presentation import msg
"""Server-side navigation over a permission-scoped run, never a loaded page."""
from django.db.models import BooleanField, Count, Q
from django.db.models.expressions import RawSQL
from rest_framework.exceptions import ValidationError

STATUSES = {'NOT_RUN', 'PASSED', 'FAILED', 'BLOCKED', 'SKIPPED', 'ERROR', 'XFAIL', 'XPASS'}


def unchecked(queryset):
    # PostgreSQL JSONB: snapshot order/step IDs are immutable; absent observations
    # count as NOT_RUN. Empty imported scenarios do not invent manual steps.
    return queryset.annotate(navigation_unchecked=RawSQL("""
        EXISTS (SELECT 1 FROM jsonb_array_elements(
            CASE WHEN jsonb_typeof(tms_execution.snapshot->'steps') = 'array'
            THEN tms_execution.snapshot->'steps' ELSE '[]'::jsonb END
        ) AS step WHERE COALESCE(
            tms_execution.results->(step->>'id')->>'status', 'NOT_RUN'
        ) = 'NOT_RUN')
    """, (), output_field=BooleanField()))


def filtered(queryset, params):
    search = params.get('search', '').strip()
    status = params.get('status', '')
    if len(search) > 240:
        raise ValidationError(msg('server.d3cb11220ebb'))
    if search:
        queryset = queryset.filter(Q(snapshot__key__icontains=search) | Q(snapshot__title__icontains=search))
    if status == 'unchecked':
        queryset = unchecked(queryset).filter(navigation_unchecked=True)
    elif status == 'not_passed':
        queryset = queryset.exclude(status='PASSED')
    elif status:
        if status not in STATUSES:
            raise ValidationError(msg('server.d2a35b7e4dba'))
        queryset = queryset.filter(status=status)
    return queryset


def summary(queryset):
    statuses = {row['status']: row['total'] for row in queryset.order_by().values('status').annotate(total=Count('id'))}
    return {'total': sum(statuses.values()), 'statuses': statuses,
            'unchecked': unchecked(queryset).filter(navigation_unchecked=True).count()}


def next_unchecked(queryset, current):
    candidates = unchecked(queryset).filter(run_id=current.run_id, navigation_unchecked=True).exclude(pk=current.pk)
    after = Q(created_at__gt=current.created_at) | Q(created_at=current.created_at, id__gt=current.id)
    return candidates.filter(after).order_by('created_at', 'id').first() or candidates.order_by('created_at', 'id').first()
