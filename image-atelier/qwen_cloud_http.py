"""Bounded DashScope HTTP. No URLs, responses or exception bodies in persisted errors."""
import io
import json
import re
import time
from contextlib import closing, nullcontext
from urllib.parse import urlsplit

import httpx
from PIL import Image
from imaging import pixel_info

API = '/api/v1'
MAX_JSON = 2 * 1024 * 1024
MAX_PNG = 24 * 1024 * 1024
# DashScope OSS result buckets only. Unknown domains require review, never a redirect.
OSS = re.compile(r'dashscope-result(?:-[a-z0-9-]+)?\.oss-[a-z0-9-]+\.aliyuncs\.com')
# Tokyo/Global returned this documented bucket. Do not allow arbitrary OSS tenants.
ACCELERATED_OSS = frozenset({'dashscope-a717.oss-accelerate.aliyuncs.com'})


class CloudError(Exception):
    def __init__(self, message, retry=False, status=None):
        self.retry, self.status = retry, status
        super().__init__(message)


def task_id(value):
    if not isinstance(value,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}',value):
        raise CloudError('タスクIDを確認できません。')
    return value


def check_url(url):
    try:
        if not isinstance(url,str) or len(url)>16384 or not url.isascii() or '\\' in url:
            raise ValueError
        parts=urlsplit(url)
        if (parts.scheme!='https' or not (OSS.fullmatch(parts.netloc) or parts.netloc in ACCELERATED_OSS)
                or not parts.path.startswith('/') or parts.fragment or any(ord(c)<=32 for c in url)):
            raise ValueError
    except ValueError:
        raise CloudError('画像の配信先を確認できません。取得を保留しました。') from None


def png_info(data):
    try:
        with Image.open(io.BytesIO(data),formats=['PNG']) as img:
            w,h=img.size
            if (img.is_animated or w*h>2048**2 or max(w,h)>8*min(w,h)
                    or img.mode not in ('RGB','RGBA','P','L','LA')):
                raise ValueError
            img.verify()
        with Image.open(io.BytesIO(data),formats=['PNG']) as img:
            img.load()
            return dict(width=w,height=h,**pixel_info(img,img.mode))
    except (ValueError, SyntaxError, OSError, Image.DecompressionBombError):
        raise CloudError('受信したPNGが不正です。',retry=True) from None


class DashScope:
    def __init__(self, transport=None):
        self.transport=transport

    def _request(self,method,url,headers,*,body=None,image=False):
        limit=MAX_PNG if image else MAX_JSON
        deadline=time.monotonic()+60
        try:
            # Transport API avoids Client's INFO logging of the entire signed request URL.
            # No cookies, implicit proxies, redirects or POST retries.
            context=(nullcontext(self.transport) if self.transport is not None
                     else httpx.HTTPTransport(retries=0,trust_env=False))
            req=httpx.Request(method,url,headers={**headers,'Accept-Encoding':'identity'},content=body,
                              extensions={'timeout':httpx.Timeout(25,connect=10).as_dict()})
            with context as transport:
                with closing(transport.handle_request(req)) as response:
                    code=response.status_code
                    if code!=200:
                        reason=('認証と権限を確認してください。' if code in (401,403) else
                                '利用制限に達しました。' if code==429 else '応答を確認できません。')
                        raise CloudError(f'HTTP {code}。{reason}',code in (408,429) or code>=500,code)
                    if response.headers.get('content-encoding','identity').lower()!='identity':
                        raise CloudError('未対応の応答圧縮です。')
                    if int(response.headers.get('content-length','0'))>limit:
                        raise CloudError('応答容量が上限を超えました。')
                    received=io.BytesIO()
                    for chunk in response.iter_bytes(65536):
                        if time.monotonic()>deadline:
                            raise CloudError('受信時間が上限を超えました。',True)
                        if received.tell()+len(chunk)>limit:
                            raise CloudError('応答容量が上限を超えました。')
                        received.write(chunk)
                    raw=received.getvalue()
            if image:
                return raw
            return json.loads(raw)
        except (httpx.HTTPError,httpx.InvalidURL,OSError,ValueError,RecursionError):
            raise CloudError('通信または応答の解析に失敗しました。',True) from None

    def call(self,profile,key,operation,*,task=None,body=None):
        base='https://'+profile.host+API
        headers={'Authorization':'Bearer '+key}
        if operation=='submit':
            headers.update({'X-DashScope-Async':'enable','Content-Type':'application/json'})
            result=self._request('POST',base+'/services/aigc/image-generation/generation',headers,body=body)
        elif operation in ('poll','cancel'):
            path=base+'/tasks/'+task_id(task)
            if operation=='cancel':
                # A successful cancellation request is not proof of CANCELED.
                self._request('POST',path+'/cancel',headers)
                return None
            result=self._request('GET',path,headers)
        else:
            raise CloudError('未対応の操作です。')
        if not isinstance(result,dict) or not isinstance(result.get('output'),dict):
            raise CloudError('タスク応答が不正です。',True)
        remote=task_id(result['output'].get('task_id'))
        if task is not None and task!=remote:
            raise CloudError('照会結果のタスクIDが一致しません。')
        return result

    def download(self,url):
        check_url(url)
        data=self._request('GET',url,{},image=True)
        return data,png_info(data)


def result_urls(response,requested):
    try:
        choices=response['output']['choices']
        urls=[part['image'] for choice in choices for part in choice['message']['content']
              if isinstance(part,dict) and 'image' in part]
        if not 1<=len(urls)<=requested:
            raise ValueError
        return urls
    except (ValueError, TypeError, KeyError):
        raise CloudError('生成結果の画像一覧を確認できません。',True) from None
