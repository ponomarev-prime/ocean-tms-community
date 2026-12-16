"""Optional, project-scoped drafting and review using a Chat Completions endpoint."""
import hashlib
import json
import os
import re
import secrets
from http.client import HTTPException
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from django.core import signing
from django.core.cache import cache
from django.shortcuts import get_object_or_404
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from .domain import access, audit
from .models import Project
from .presentation import msg


TTL = 300
SALT = 'community.assistant.preview.v1'
PROMPTS = {'author': 'assistant.authorPrompt', 'reviewer': 'assistant.reviewerPrompt', 'chat': 'assistant.chatPrompt'}
ROLES = tuple(PROMPTS)
EFFORTS = ('default', 'minimal', 'low', 'medium', 'high')
SENSITIVE = re.compile(r'@|https?://|-----BEGIN |\bbearer\s+|\b(?:token|secret|password|api[_-]?key)\s*[:=]|ghp_|glpat-|sk-proj-', re.I)


def reject():
    raise ValidationError({'detail': msg('assistant.invalid')})


def configured(project):
    """Only operator-specified destinations. Never accept a URL or token from a client."""
    try:
        table = json.loads(os.environ.get('TMS_AI_ROLES', '{}'))
        roles = table.get(str(project.pk), {})
        result = {}
        for role in ROLES:
            if role not in roles:
                continue
            spec = roles[role]
            if not isinstance(spec, dict) or set(spec) - {'instructions'} != {'url', 'model', 'key_env', 'effort'}:
                continue
            if not all(isinstance(value, str) and value for value in spec.values()):
                continue
            instruction = spec.get('instructions', '')
            if len(instruction) > 1200 or SENSITIVE.search(instruction):
                continue
            target = urlsplit(spec['url'])
            if (target.scheme != 'https' or not target.hostname or target.username is not None or target.password is not None
                    or target.query or target.fragment or not target.path.endswith('/chat/completions')
                    or not re.fullmatch(r'TMS_AI_KEY_[A-Z0-9_]{1,48}', spec['key_env'])
                    or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:/-]{0,126}', spec['model'])
                    or spec['effort'] not in EFFORTS or not os.environ.get(spec['key_env'])):
                continue
            result[role] = spec
        return result
    except (ValueError, AttributeError, TypeError):
        return {}


def describe(spec):
    return {'destination': urlsplit(spec['url']).netloc, 'model': spec['model'], 'effort': spec['effort']}


def prepare(body, spec):
    text = body.get('text')
    if not isinstance(text, str) or not text.strip() or len(text) > 6000 or '\x00' in text:
        reject()
    if SENSITIVE.search(text):
        raise ValidationError({'detail': msg('assistant.sensitive')})
    system = msg(PROMPTS[body['role']])
    if spec.get('instructions'):
        system += '\n' + spec['instructions']
    request = {
        'model': spec['model'],
        'messages': [
            {'role': 'system', 'content': system},
            {'role': 'user', 'content': text},
        ],
        'stream': False,
    }
    if spec['effort'] != 'default':
        request['reasoning_effort'] = spec['effort']
    return json.dumps(request, ensure_ascii=False, indent=2)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def complete(spec, payload):
    token = os.environ[spec['key_env']]
    request = Request(spec['url'], data=payload.encode('utf-8'), headers={
        'Content-Type': 'application/json', 'Authorization': 'Bearer ' + token,
    })
    with build_opener(NoRedirect()).open(request, timeout=40) as response:
        raw = response.read(128001)
    if len(raw) > 128000:
        raise ValueError
    choice = json.loads(raw)['choices'][0]
    if not isinstance(choice, dict) or not isinstance(choice.get('message'), dict):
        raise ValueError
    message = choice['message']
    answer = message['content']
    if (choice.get('finish_reason') != 'stop' or message.get('tool_calls')
            or not isinstance(answer, str) or not answer.strip() or len(answer) > 6000
            or '\x00' in answer or token in answer):
        raise ValueError
    return answer


class Assistant(APIView):
    def initial(self, request, project_id, **kwargs):
        super().initial(request, project_id=project_id, **kwargs)
        self.project = get_object_or_404(Project, pk=project_id)
        access(request.user, self.project, write=True)
        self.routes = configured(self.project)

    def get(self, request, project_id):
        return Response({role: describe(spec) for role, spec in self.routes.items()})

    def post(self, request, project_id):
        body = request.data
        if not isinstance(body, dict) or body.get('role') not in ROLES:
            reject()
        role = body['role']
        spec = self.routes.get(role)
        if not spec or set(body) not in ({'role', 'text'}, {'role', 'text', 'ticket'}):
            reject()
        payload = prepare(body, spec)
        # Bind the actual request bytes and destination to this actor, role and project.
        digest = hashlib.sha256(json.dumps([request.user.pk, str(project_id), role, spec, payload],
                                           sort_keys=True).encode()).hexdigest()
        if 'ticket' not in body:
            ticket = signing.dumps([digest, secrets.token_hex(16)], salt=SALT)
            return Response({'ticket': ticket, 'payload': payload, **describe(spec)})
        if not isinstance(body['ticket'], str) or len(body['ticket']) > 512:
            reject()
        try:
            expected, nonce = signing.loads(body['ticket'], salt=SALT, max_age=TTL)
        except signing.BadSignature:
            reject()
        if digest != expected or not cache.add('assistant:used:' + nonce, True, timeout=TTL + 1):
            reject()
        audit(request.user, self.project, 'assistant.confirm', nonce, {'role': role})
        try:
            answer = complete(spec, payload)
        except (OSError, HTTPException, ValueError, LookupError, TypeError, RecursionError):
            return Response({'detail': msg('assistant.failure')}, status=502)
        return Response({'answer': answer})
