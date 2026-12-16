from tms.presentation import msg
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError
from rest_framework.views import exception_handler
from rest_framework.response import Response

def handler(exc,context):
    if isinstance(exc,DjangoValidationError):return Response({'detail':msg('server.01cf4dfb4ac2')},status=400)
    if isinstance(exc,IntegrityError):return Response({'detail':msg('server.5dbd5774063a')},status=409)
    return exception_handler(exc,context)
