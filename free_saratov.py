#!/usr/bin/env python3
"""Free-entry events from scoped official library announcements. No paid services."""
import argparse, concurrent.futures, datetime as dt, hashlib, html, json, os, re, time
from pathlib import Path
from urllib.parse import urljoin
from zoneinfo import ZoneInfo
import requests
from bs4 import BeautifulSoup
ROOT=Path(__file__).resolve().parent; OUT=ROOT/'free-preview'; STATE=ROOT/'state'/'free_saratov.json'
MONTHS='января февраля марта апреля мая июня июля августа сентября октября ноября декабря'.split()
TZ=ZoneInfo('Europe/Saratov')
FREE=re.compile(r'\b(?:вход\s+(?:свободный|бесплатный)|участие\s+бесплатно(?:е)?|посещение\s+бесплатно(?:е)?)\b',re.I)
BAD=re.compile(r'вход\s+(?:не\s+свободный|не\s+бесплатный|платный)|участие\s+платное|регистрация\s+платная|платн\w*\s+регистрац|свободный\s+(?:для|при|по)\b|(?:стоимость|цена|оплата|взнос|депозит|пожертвовани[ея])\s*[:—–-]?\s*\d|\d[\d\s]*\s*(?:₽|руб\b)|только\s+для|для\s+льготн|по\s+пушкинской\s+карт|по\s+программе\s+[«"]?пушкинская',re.I)
DATE=re.compile(r'\b(\d{1,2})\s+('+'|'.join(MONTHS)+r')(?:\s+(20\d{2})\b)?',re.I)
TIME=re.compile(r'\b(?:в|начало\s*(?:в|:)?|время\s+начала\s*:)\s*(\d{1,2})[.:](\d{2})\b',re.I)

def clean(s):return re.sub(r'\s+',' ',str(s or '')).strip()
def soup(text):return BeautifulSoup(text,'html.parser')
def get(url):
 r=requests.get(url,timeout=(10,25),headers={'User-Agent':'Mozilla/5.0 (compatible; SaratovAfisha/1.2)'})
 r.raise_for_status();r.encoding=r.apparent_encoding;return r.text

def calendar_date(day,month,year,anchor):
 y=int(year) if year else anchor.year
 if not year and anchor.month==12 and month==1:y+=1
 return dt.date(y,month,int(day))
def date_mentions(text,anchor):
 out=[]
 for m in DATE.finditer(text):
  try:out.append(calendar_date(m[1],MONTHS.index(m[2].lower())+1,m[3],anchor))
  except ValueError:pass
 return out

def sarcbs_list(text,ref):
 s=soup(text);anchors=[]
 for v in re.findall(r'\b\d{2}\.\d{2}\.20\d{2}\b',s.get_text(' ',strip=True)):
  try:
   d=dt.datetime.strptime(v,'%d.%m.%Y').date()
   if ref-dt.timedelta(days=14)<=d<=ref:anchors.append(d)
  except ValueError:pass
 # The calendar omits year. Require evidence that this is a recently updated page.
 if not anchors:raise RuntimeError('No recent dated news on calendar; year cannot be grounded')
 anchor=max(anchors);out=[]
 for card in s.select('.anonitem'):
  date=card.select_one('.dateanons');name=card.select_one('.anonsname');a=card.select_one('.anonsname a')
  if not date or not name or not a:continue
  dates=date_mentions(date.get_text(' ',strip=True),anchor);tm=TIME.search(name.get_text(' ',strip=True))
  if len(set(dates))!=1 or not tm:continue
  d=dates[0]
  if not ref<=d<=ref+dt.timedelta(days=6):continue
  h,mi=int(tm[1]),int(tm[2])
  if h>23 or mi>59:continue
  out.append(dict(title=clean(a.text),date=str(d),time=f'{h:02}:{mi:02}',url=urljoin('https://sarcbs.ru',a['href']),source='ЦБС Саратова',kind='cbs',year_basis=f'Текущая афиша; последние датированные новости {anchor}'))
 return out

def sounb_list(text,ref):
 s=soup(text);out=[]
 for card in s.select('.news-item'):
  a=card.select_one('.news-title a');tim=card.select_one('.timem')
  if not a or not tim:continue
  t=clean(tim.text)
  # Multi-day exhibitions need opening-days checks; skip instead of inventing daily sessions.
  if re.search(r'\d{2}\.\d{2}\.\d{4}\s*[-–]',t):continue
  m=re.match(r'(\d{2}\.\d{2}\.\d{4})\s+[Вв]\s+(\d{1,2})[.:](\d{2})',t)
  if not m:continue
  try:d=dt.datetime.strptime(m[1],'%d.%m.%Y').date()
  except ValueError:continue
  if ref<=d<=ref+dt.timedelta(days=6):out.append(dict(title=clean(a.text),date=str(d),time=f'{int(m[2]):02}:{m[3]}',url=urljoin('https://www.sounb.ru',a['href']),source='СОУНБ',kind='sounb',year_basis='Полная дата в официальной афише'))
 return out

def verify(candidate,text,ref):
 s=soup(text);node=s.select_one('.catalog-element') if candidate['kind']=='cbs' else s.select_one('.news-detail')
 if not node:return None,'Не найден текст самого анонса'
 for x in node.select('script,style,nav,footer'):x.decompose()
 body=clean(node.get_text(' ',strip=True));match=FREE.search(body)
 if not match:return None,'Нет явного подтверждения бесплатного входа в тексте события'
 if BAD.search(body):return None,'Обнаружена оплата или ограничение бесплатного входа'
 if re.search(r'отмен[её]н|перенес[её]н|онлайн|виртуальн',body,re.I):return None,'Отмена, перенос или онлайн-формат'
 e=dict(candidate);d=dt.date.fromisoformat(e['date'])
 dates=set(date_mentions(body,d));times={f'{int(m[1]):02}:{m[2]}' for m in TIME.finditer(body)}
 # Reject mismatches and ambiguous multi-session announcements.
 if candidate['kind']=='cbs' and (dates!={d} or times!={e['time']}):return None,'Дата/время не подтверждены подробно либо противоречат календарю'
 if candidate['kind']=='sounb':
  full=re.search(r'\b\d{2}\.\d{2}\.20\d{2}\b',body)
  if not full or full[0]!=d.strftime('%d.%m.%Y'):return None,'Расхождение даты на странице события'
  if times and times!={e['time']}:return None,'Расхождение времени'
 if not times:return None,'Нет явно указанного времени в подробном анонсе'
 # Prefer the physical address in the event body; never pull an address from site footer.
 addr=re.search(r'(?:по\s+адресу|жд[её]м\s+вас\s+по\s+адресу)\s*:?\s*(.{5,160}?)(?=\s+(?:Справки|Вход|Телефон|Регистрац)|$)',body,re.I)
 if not addr:return None,'Нет адреса в тексте самого события'
 e['address']=clean(addr[1]).rstrip('.');e['proof']=match[0]
 e['condition']='Требуется предварительная регистрация/запись: условия по ссылке.' if re.search(r'регистрац|предварительн\w*\s+запис',body,re.I) else 'В анонсе предварительная запись не указана.'
 e['key']=hashlib.sha256((e['url']+'|'+e['date']+'|'+e['time']).encode()).hexdigest()[:24]
 return e,None

def collect(ref):
 candidates=[];audit=[]
 for url,parser in [('https://sarcbs.ru/',sarcbs_list),('https://www.sounb.ru/events/',sounb_list)]:
  try:
   es=parser(get(url),ref);candidates.extend(es);audit.append(dict(url=url,status='ok',candidates=len(es)))
  except Exception as ex:audit.append(dict(url=url,status='error',error=type(ex).__name__))
 def work(c):
  try:return c,*verify(c,get(c['url']),ref)
  except Exception as ex:return c,None,type(ex).__name__
 result=[]
 with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
  for c,e,error in pool.map(work,candidates[:20]):
   audit.append(dict(url=c['url'],title=c['title'],status='accepted' if e else 'excluded',reason=error or e['proof']))
   if e:result.append(e)
 unique={e['key']:e for e in result}
 return sorted(unique.values(),key=lambda x:(x['date'],x['time'],x['title']))[:7],audit

def render(events,ref):
 title=f'<b>🆓 Бесплатно в Саратове</b>\n{ref:%d.%m} — {ref+dt.timedelta(days=6):%d.%m.%Y}\n\n'
 blocks=[]
 for e in events:
  d=dt.date.fromisoformat(e['date']);blocks.append(f'<b>{d:%d.%m} · {e["time"]} — {html.escape(e["title"][:180])}</b>\n📍 {html.escape(e["address"][:180])}\n🎟 Вход свободный — подтверждено в анонсе.\n{html.escape(e["condition"])}\n<a href="{html.escape(e["url"],quote=True)}">Подробности · {html.escape(e["source"])}</a>')
 if events:blocks.append('Сохраните подборку и перешлите тому, с кем хотите сходить.\nПеред поездкой проверьте изменения и условия записи у организатора.\n\n<a href="https://t.me/afisha_saratov_oblast">Афиша Саратова и области</a>')
 else:blocks.append('Подтверждённых бесплатных событий с согласованными датой, временем и адресом не найдено. Автоматическая публикация будет пропущена.')
 chunks=[];cur=title
 for b in blocks:
  if len(cur)+len(b)>3400:chunks.append(cur);cur=title
  cur+=b+'\n\n'
 if cur.strip():chunks.append(cur)
 return chunks

def save(state):
 STATE.parent.mkdir(exist_ok=True);tmp=STATE.with_suffix('.tmp');tmp.write_text(json.dumps(state,ensure_ascii=False,indent=2));tmp.replace(STATE)
def publish(chunks,ref):
 token=os.environ.get('TELEGRAM_BOT_TOKEN','');chat=os.environ.get('TELEGRAM_CHAT_ID','')
 if not token or not chat:raise RuntimeError('Missing Telegram secrets')
 state=json.loads(STATE.read_text()) if STATE.exists() else {};year,week,_=ref.isocalendar();key=f'{year}-W{week:02}'
 record=state.setdefault(key,{'payload':chunks,'parts':{}})
 for i,text in enumerate(record['payload']):
  if record['parts'].get(str(i))=='sent':continue
  if record['parts'].get(str(i))=='sending':raise RuntimeError('Delivery uncertain; inspect channel and state/free_saratov.json')
  record['parts'][str(i)]='sending';save(state)
  try:
   r=requests.post(f'https://api.telegram.org/bot{token}/sendMessage',json={'chat_id':chat,'text':text,'parse_mode':'HTML','link_preview_options':{'is_disabled':True}},timeout=(10,40));data=r.json()
  except Exception:raise RuntimeError('Telegram delivery uncertain; no automatic retry') from None
  if not data.get('ok'):
   if r.status_code>=500:raise RuntimeError('Telegram server error; delivery uncertain')
   record['parts'][str(i)]='failed';save(state);raise RuntimeError('Telegram error '+str(data.get('error_code')))
  record['parts'][str(i)]='sent';save(state);time.sleep(1.1)
 print('Weekly free digest sent / already sent')

def main():
 ap=argparse.ArgumentParser();ap.add_argument('--publish',action='store_true');args=ap.parse_args();ref=dt.datetime.now(TZ).date();OUT.mkdir(exist_ok=True)
 events,audit=collect(ref);chunks=render(events,ref)
 (OUT/'events.json').write_text(json.dumps(events,ensure_ascii=False,indent=2));(OUT/'sources.json').write_text(json.dumps(audit,ensure_ascii=False,indent=2))
 (OUT/'free.html').write_text('<!doctype html><meta charset="utf-8"><style>body{max-width:740px;margin:30px auto;font:18px/1.5 Arial;background:#f0f2f4}article{white-space:pre-wrap;background:white;padding:24px;margin:20px;border-radius:16px}</style>'+''.join('<article>'+c+'</article>' for c in chunks))
 (OUT/'free.txt').write_text('\n\n---\n\n'.join(chunks));print('Confirmed free events:',len(events))
 if args.publish:
  if events:publish(chunks,ref)
  elif all(x.get('status')=='error' for x in audit):raise RuntimeError('All sources failed; no publication')
  else:print('No verified free events; no publication')

if __name__=='__main__':main()
