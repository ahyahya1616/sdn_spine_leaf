"""Client REST générique fourni ; aucune décision de routage."""
import os
import requests

class Onos:
    def __init__(self):
        self.base = os.getenv('ONOS_URL', 'http://127.0.0.1:8181/onos/v1').rstrip('/')
        self.session = requests.Session()
        self.session.auth = (os.getenv('ONOS_USER', 'onos'), os.getenv('ONOS_PASSWORD', 'rocks'))
        self.session.headers['Accept'] = 'application/json'

    def request(self, method, path, **kwargs):
        r = self.session.request(method, self.base + '/' + path.lstrip('/'), timeout=8, **kwargs)
        if not r.ok:
            raise RuntimeError(f'{method} {path}: HTTP {r.status_code} {r.text[:300]}')
        return r.json() if r.content else None

    def get(self, path):
        return self.request('GET', path)

    def add_flows(self, rules, app_id):
        return self.request('POST', 'flows', params={'appId': app_id}, json={'flows': rules})['flows']

    def delete_flow(self, device, flow_id):
        return self.request('DELETE', f'flows/{device}/{flow_id}')
