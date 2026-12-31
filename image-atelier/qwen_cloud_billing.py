"""Local USD estimates. Reservations and settlement both belong to the original JST day."""
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
import re

from billing import JST, usage_summary
from persistence import now, safe_id
from qwen_cloud import PROVIDER, SERVICES


@dataclass(frozen=True)
class Rates:
    """Trusted price snapshot in millionths of USD per image, never from a job request."""
    input: int
    output_1k: int
    output_2k: int
    checked: str

    def __post_init__(self):
        if (any(type(n) is not int or n<=0 for n in (self.input,self.output_1k,self.output_2k))
                or self.output_2k<self.output_1k or not re.fullmatch(r'\d{4}-\d{2}-\d{2}',self.checked)):
            raise ValueError('単価を確認してください。')

    def cost(self,inputs,outputs,high):
        return (inputs*self.input+outputs*(self.output_2k if high else self.output_1k))/1_000_000


# Published list prices checked separately for both providers. No cross-profile fallback.
PRICES = {
    (service,region,scope): Rates(*values,'2026-12-31')
    for service in ('modelstudio','qwencloud')
    for region,scope,values in (
        ('ap-northeast-1','global',(7067,11307,22613)),
        ('ap-southeast-1','global',(7067,11307,22613)),
        ('ap-southeast-1','international',(8000,12000,24000)))
}


def rates_for(profile):
    return PRICES.get((profile.service,profile.region,profile.scope)) if profile else None


def is_2k(pixels):
    return pixels>2_250_000


def quote(profile,manifest,p):
    rates=rates_for(profile)
    high=p['auto_size'] or is_2k(p['width']*p['height'])
    inputs,outputs=manifest['input_count'],manifest['output_count']
    result=dict(tier='2K' if high else '1K',auto=p['auto_size'],amount=None,
                service=SERVICES[profile.service] if profile else None,
                region=profile.region if profile else None,scope=profile.scope if profile else None,
                profile=profile.name if profile else None,version=profile.version if profile else None)
    if rates:
        result.update(amount=rates.cost(inputs,outputs,high),input_cost=rates.cost(inputs,0,high),
                      output_cost=rates.cost(0,outputs,high),checked=rates.checked)
        if p.get('guide_from_mask') or p.get('guide_id'):
            result['guide_cost']=rates.cost(1,0,high)
    return result


def money(value):
    if isinstance(value,bool) or not isinstance(value,(str,float,int)):
        raise ValueError('金額を米ドルで指定してください。')
    try:
        amount=Decimal(str(value))
        if not amount.is_finite() or amount<0 or amount>999_999_999 or amount.as_tuple().exponent < -6:
            raise ValueError
        return float(amount)
    except (ValueError,InvalidOperation):
        raise ValueError('金額は0以上、999999999以下、小数点以下6桁以内の米ドルで指定してください。') from None


def limits(data):
    if not isinstance(data,dict):
        raise ValueError('予算設定が不正です。')
    result={}
    for key in ('qwen','total'):
        rule=data.get(key,{})
        if (not isinstance(rule,dict) or rule.get('mode','off') not in ('off','notify','stop')
                or rule.get('period','month') not in ('day','month')):
            raise ValueError('予算の期間・制限方法を確認してください。')
        amount=money(rule.get('amount',0))
        mode=rule.get('mode','off')
        if mode!='off' and not amount:
            raise ValueError('通知・停止の金額は0より大きい値を指定してください。')
        result[key]=dict(mode=mode,period=rule.get('period','month'),amount=amount)
    return result


def _decimal(value):
    return Decimal(str(value or 0))


def report(jobs,settings,at=None):
    current=(at or datetime.now(JST)).astimezone(JST).date()
    rules=limits(settings.get('cloud_limits',{}))
    openai=usage_summary(jobs,settings,at)
    booked={k:Decimal(0) for k in ('day','month','all')}
    held=Decimal(0)
    for job in jobs:
        if job['params']['provider']!=PROVIDER:
            continue
        held+=_decimal(job.get('unconfirmed',job.get('reserved')))
        amount=_decimal(job.get('estimate'))
        booked['all']+=amount
        try:
            day=(date.fromisoformat(job['reservation_date']) if job.get('reservation_date')
                 else datetime.fromisoformat(job['created']).astimezone(JST).date())
        except (KeyError,TypeError,ValueError):
            continue
        if day==current:
            booked['day']+=amount
        if (day.year,day.month)==(current.year,current.month):
            booked['month']+=amount
    groups={}
    for key,rule in rules.items():
        joint=key=='total'
        totals={period:float(value+(_decimal(round(openai['totals'][period]['estimate'],12)) if joint else 0))
                for period,value in booked.items()}
        pending=held+(_decimal(round(openai['pending_allowance'],12)) if joint else 0)
        used=_decimal(totals[rule['period']])+pending
        remaining=_decimal(rule['amount'])-used
        groups[key]=dict(**rule,totals=totals,held=float(pending),used=float(used),
                         remaining=float(remaining) if rule['mode']!='off' else None,
                         notice=rule['mode']=='notify' and remaining<=0)
    return {**openai,'cloud':groups}


def check_budget(store,provider,amount,*,exclude=None,at=None):
    """Called with the Store admission lock. Exclude this reservation on the second check."""
    settings=store.settings()
    rules=limits(settings.get('cloud_limits',{}))
    keys=('qwen','total') if provider==PROVIDER else ('total',)
    if not any(rules[k]['mode']=='stop' for k in keys):
        return
    if amount is None or amount<=0:
        raise ValueError('単価または仮計上額が不明なため、予算を確認できません。')
    rows=[j for j in store.jobs() if j['id']!=exclude]
    groups=report(rows,settings,at)['cloud']
    for k in keys:
        if groups[k]['mode']=='stop' and _decimal(amount)>_decimal(groups[k]['remaining']):
            label='Qwen' if k=='qwen' else 'クラウド合計'
            raise ValueError(label+'の予算を超えるため送信できません。')


def settle(job,usage):
    if not isinstance(usage,dict):
        return
    counts=('input_image_count','output_image_count','output_width','output_height')
    if any(type(usage.get(k)) is not int for k in counts):
        return
    inputs,outputs,w,h=(usage[k] for k in counts)
    if (inputs!=job['manifest']['input_count'] or not 1<=outputs<=job['params']['n']
            or min(w,h)<1 or w*h>2048**2):
        return
    high=is_2k(w*h)
    tier='qima_output_2k' if high else 'qima_output_1k'
    if usage.get('output_image_type',tier)!=tier:
        return
    amount=Rates(**job['rates']).cost(inputs,outputs,high)
    job['usage']={**{k:usage[k] for k in counts},'output_image_type':tier}
    if job.get('budget_status') in ('manual_paid','manual_free'):
        if amount!=job.get('estimate') and job.get('late_estimate')!=amount:
            job.update(late_estimate=amount,needs_review=True,settlement_version=job['settlement_version']+1)
        return
    if job.get('budget_status')=='settled_estimate':
        return
    job.update(estimate=amount,reserved=0,unconfirmed=0,budget_status='settled_estimate',
               settlement_version=job['settlement_version']+1)


def eligible(job):
    return (job['params']['provider']==PROVIDER and bool(job.get('sent_at'))
            and job['status'] not in ('queued','sending')
            and (job.get('unconfirmed',0)>0 or job.get('needs_review') or job.get('settlements')))


def record(job):
    return {key:job.get(key) for key in (
        'id','phase','sent_at','reservation_date','initial_reservation','unconfirmed','estimate',
        'settlement_version','budget_status','needs_review','late_estimate','settlements','cloud_deadline')}


def resolve(store,ident,data):
    from core import JobConflict
    safe_id(ident)
    if not isinstance(data,dict):
        raise ValueError('精算内容が不正です。')
    operation=safe_id(data.get('operation'))
    choice=data.get('choice')
    reason=data.get('reason')
    if (choice not in ('paid','free','pending') or type(data.get('version')) is not int
            or not isinstance(reason,str) or not 1<=len(reason.strip())<=300):
        raise ValueError('精算結果と理由（1〜300文字）を入力してください。')
    amount=money(data.get('amount')) if choice=='paid' else 0 if choice=='free' else None
    if choice=='paid' and amount<=0:
        raise ValueError('課金済みの場合は確認した金額を入力してください。')
    with store.cloud.lock,store.lock:
        job=store.job(ident)
        if not eligible(job):
            raise ValueError('このジョブは手動精算の対象外です。')
        history=job.setdefault('settlements',[])
        for entry in history:
            if entry['operation']==operation:
                if (entry['choice'],entry['after'],entry['reason'])!=(choice,amount,reason.strip()):
                    raise JobConflict('同じ操作IDで精算内容を変更できません。')
                return record(job)
        if job['settlement_version']!=data['version']:
            raise JobConflict('精算結果が更新されました。一覧を再取得してください。')
        held=job['initial_reservation'] if choice=='pending' else 0
        history.append(dict(operation=operation,at=now(),reason=reason.strip(),choice=choice,
                            before=job.get('estimate'),before_status=job['budget_status'],
                            after=amount,held_before=job['unconfirmed'],held_after=held))
        job.update(estimate=amount,reserved=held,unconfirmed=held,budget_status='manual_'+choice,
                   needs_review=False,settlement_version=job['settlement_version']+1)
        store.save_job(job)
        return record(job)
