"""Tencent Cloud SMS SendSms adapter for the private site's own login."""

import hashlib
import hmac
import json
import time
import urllib.request
from datetime import datetime, timezone


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())


class TencentSms:
    def __init__(self, config):
        names = ('secret_id', 'secret_key', 'app_id', 'sign_name', 'template_id', 'region')
        if any(not isinstance(config.get(name), str) or not config[name] for name in names):
            raise ValueError('Incomplete Tencent SMS configuration')
        self.config = config

    def send(self, phone, code):
        config = self.config
        host = 'sms.tencentcloudapi.com'
        action = 'SendSms'
        content_type = 'application/json; charset=utf-8'
        algorithm = 'TC3-HMAC-SHA256'
        timestamp = int(time.time())
        day = datetime.fromtimestamp(timestamp, timezone.utc).strftime('%Y-%m-%d')
        body = json.dumps({
            'PhoneNumberSet': [phone], 'SmsSdkAppId': config['app_id'],
            'SignName': config['sign_name'], 'TemplateId': config['template_id'],
            'TemplateParamSet': [code],
        }, ensure_ascii=False, separators=(',', ':')).encode()
        signed_headers = 'content-type;host;x-tc-action'
        canonical_headers = f'content-type:{content_type}\nhost:{host}\nx-tc-action:{action.lower()}\n'
        canonical = ('POST\n/\n\n' + canonical_headers + '\n' + signed_headers + '\n' +
                     hashlib.sha256(body).hexdigest())
        scope = day + '/sms/tc3_request'
        to_sign = (f'{algorithm}\n{timestamp}\n{scope}\n' +
                   hashlib.sha256(canonical.encode()).hexdigest())
        date_key = hmac.digest(('TC3' + config['secret_key']).encode(), day.encode(), 'sha256')
        service_key = hmac.digest(date_key, b'sms', 'sha256')
        signing_key = hmac.digest(service_key, b'tc3_request', 'sha256')
        signature = hmac.digest(signing_key, to_sign.encode(), 'sha256').hex()
        request = urllib.request.Request('https://' + host + '/', body, {
            'Authorization': f'{algorithm} Credential={config["secret_id"]}/{scope}, '
                             f'SignedHeaders={signed_headers}, Signature={signature}',
            'Content-Type': content_type, 'Host': host, 'X-TC-Action': action,
            'X-TC-Version': '2021-01-11', 'X-TC-Region': config['region'],
            'X-TC-Timestamp': str(timestamp),
        })
        with OPENER.open(request, timeout=8) as response:
            status = json.load(response)['Response'].get('SendStatusSet', [])
        if len(status) != 1 or status[0].get('Code') != 'Ok':
            raise RuntimeError('Tencent Cloud did not accept the message')
