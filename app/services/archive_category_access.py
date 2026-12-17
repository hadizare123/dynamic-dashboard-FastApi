"""Archive permissions shared by the session and document endpoints."""
import os

from app.models.resources import AccessLevel
from app.services.effective_access import calculate_effective_access

FORM_CODE = 'archive.categories'
RESOURCES = ('form', 'title', 'code', 'icon', 'create', 'update', 'delete', 'reload',
             'list', 'list.title', 'list.code')


def archive_permissions(db, user):
    enforce = os.getenv('DASHBOARD_ENFORCE_ARCHIVE_CATEGORY_ACCESS', '').strip().lower() in {'1', 'true'}
    access = calculate_effective_access(db, user.user_id)
    levels = {
        key: int(access.level_for(FORM_CODE if key == 'form' else f'{FORM_CODE}.{key}'))
        if enforce or not user.is_admin else int(AccessLevel.OPEN)
        for key in RESOURCES
    }

    def allowed(*codes):
        return user.is_admin or all(access.level_for(f'archive.{code}') == AccessLevel.OPEN for code in codes)

    permissions = {
        'documents': access.level_for('archive.documents') == AccessLevel.OPEN,
        'categories': levels['form'] == AccessLevel.OPEN,
        'settings': allowed('settings', 'settings.path', 'settings.pdf_path'),
        'save': allowed('settings', 'settings.path', 'settings.pdf_path', 'settings.save'),
        'convert_pdf': allowed('convert_pdf'),
        'convert': allowed('convert_pdf', 'convert_pdf.folder', 'convert_pdf.convert'),
        'pdf_pending': allowed('pdf_pending'),
        'category': allowed('pdf_pending', 'pdf_pending.category'),
        'approve': allowed('pdf_pending', 'pdf_pending.category', 'pdf_pending.approve'),
    }
    return {'archiveAccess': permissions, 'archiveCategoryAccess': levels}
