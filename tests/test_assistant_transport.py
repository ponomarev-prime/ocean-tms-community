"""Loopback HTTPS test with a short-lived certificate and no external services."""
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from ipaddress import ip_address
import json
import secrets
import ssl
import threading

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec


def test_confirmed_chat_over_tls(world, tmp_path, monkeypatch):
    address = '127.0.0.1'
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, 'localhost')])
    now = datetime.now(timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(minutes=1)).not_valid_after(now + timedelta(minutes=5))
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ip_address(address))]), critical=False)
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
            .add_extension(x509.KeyUsage(True, False, False, False, False, True, True, False, False), critical=True)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
            .sign(key, hashes.SHA256()))
    chain = tmp_path / 'chain.pem'
    private = tmp_path / 'private.pem'
    chain.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    private.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                          serialization.NoEncryption()))
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(chain, private)
    monkeypatch.setenv('SSL_CERT_FILE', str(chain))
    monkeypatch.setenv('no_proxy', address)
    token = secrets.token_urlsafe(32)
    captured = []

    class Provider(BaseHTTPRequestHandler):
        def do_POST(self):
            captured.append((self.path, self.headers['Authorization'] == 'Bearer ' + token,
                             self.rfile.read(int(self.headers['Content-Length']))))
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.end_headers()
            self.wfile.write(json.dumps({'choices': [
                {'message': {'content': 'Сравните номера заказов.'}, 'finish_reason': 'stop'}
            ]}).encode())

    with HTTPServer((address, 0), Provider) as server:
        server.socket = context.wrap_socket(server.socket, server_side=True)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            spec = dict(url=f'https://{address}:{server.server_port}/v1/chat/completions',
                        model='sample/chat', key_env='TMS_AI_KEY_LOCAL', effort='default')
            monkeypatch.setenv(spec['key_env'], token)
            monkeypatch.setenv('TMS_AI_ROLES', json.dumps({str(world.project.pk): {'chat': spec}}))
            endpoint = f'/api/v1/projects/{world.project.pk}/assistant/'
            client = world.clients['owner']
            body = dict(role='chat', text='Как обнаружить повтор заказа?')
            preview = client.post(endpoint, body, format='json').json()
            assert not captured
            body['ticket'] = preview['ticket']
            response = client.post(endpoint, body, format='json')
            assert response.json() == {'answer': 'Сравните номера заказов.'}
            assert captured == [('/v1/chat/completions', True, preview['payload'].encode())]
        finally:
            server.shutdown()
            thread.join()
