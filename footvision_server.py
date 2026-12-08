from zoneinfo import ZoneInfo
import threading,hmac,os,json,urllib.request,urllib.error,math,time,datetime
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from html import escape
cache={}
def api(path):
 t=time.time()
 if path in cache and t-cache[path][0]<900:return cache[path][1]
 req=urllib.request.Request('https://api.football-data.org/v4/'+path,headers={'X-Auth-Token':os.environ['FOOTBALL_DATA_TOKEN'].strip()})
 with urllib.request.urlopen(req,timeout=20) as r:d=json.load(r)
 cache[path]=(t,d)
 return d
def predict(h,a):
 p=lambda l,k:math.exp(-l)*l**k/math.factorial(k)
 scores=[(i,j,p(h,i)*p(a,j)) for i in range(12) for j in range(12)]
 total=sum(v for i,j,v in scores)
 pct=lambda f:round(100*sum(v for i,j,v in scores if f(i,j))/total)
 best=max(scores,key=lambda x:x[2])
 return [pct(lambda i,j:i>j),pct(lambda i,j:i==j),pct(lambda i,j:i<j),pct(lambda i,j:i+j>1),pct(lambda i,j:i+j>2),pct(lambda i,j:i>0 and j>0),f'{best[0]}-{best[1]}',pct(lambda i,j:i>=j),pct(lambda i,j:i<=j),pct(lambda i,j:i!=j),pct(lambda i,j:i+j<=2)]
def rates(rows,home,away):
 def team(t):
  r=[x for x in rows if x['team']['id']==t and x['playedGames']>=3]
  if not r:return None
  x=r[0];return x['goalsFor']/x['playedGames'],x['goalsAgainst']/x['playedGames']
 h,a=team(home),team(away)
 if not h or not a:return None
 return predict(max(.15,(h[0]+a[1])/2*1.1),max(.15,(a[0]+h[1])/2*.9))
class Handler(BaseHTTPRequestHandler):
 def do_HEAD(self):
  self.send_response(200);self.end_headers()
 def do_POST(self):
  secret=os.getenv('TELEGRAM_BOT_TOKEN','').strip()
  if self.path!='/api/telegram/publish' or not secret or not hmac.compare_digest(self.headers.get('Authorization',''),'Bearer '+secret):
   self.send_error(403);return
  try:
   port=int(os.getenv('PORT','10000'))
   with urllib.request.urlopen(f'http://127.0.0.1:{port}/api/predictions',timeout=120) as response:data=json.load(response)
   today=str(datetime.datetime.now(ZoneInfo('Europe/Paris')).date())
   if data.get('errors'):raise ValueError('source unavailable')
   picks=[]
   for m in data['matches']:
    if m['date']==today:
     for market,p in (m.get('probabilities') or {}).items():
      if isinstance(p,int) and p>=70:picks.append((p,m['match'],market,m['league'],m.get('hour','')))
   from html import unescape
   ranked=sorted(picks,reverse=True)
   top=[];seen=set()
   for item in ranked:
    if item[1] not in seen:top.append(item);seen.add(item[1])
   def fmt(item):
    p,name,market,league,hour=item
    return f'⚽ {unescape(name)}\n🏆 {league} • ⏰ {hour} Paris\n🎯 {market} — {p}%\n'+('🟩'*(p//10)+'⬜'*(10-p//10))
   lines=[fmt(x) for x in top]
   if not ranked:lines=[]
   if not lines:lines=['Aucune prévision vérifiée à 70 % ou plus.']
   header='⚡ FOOTVISION AI | PRÉDICTIONS DU JOUR — '+today+f'\n📋 {len(top)} matchs sélectionnés • seuil 70 %'
   footer='\n\n📊 Modèle statistique Poisson • Probabilités non calibrées. Aucun gain garanti.\n🌐 https://footvision-ai-s79k.onrender.com'
   chunks=[];part=''
   for line in lines:
    if len((part+'\n\n'+line).encode('utf-16-le'))//2>3400:
     chunks.append(part);part=''
    part+=( '\n\n' if part else '')+line
   if part:chunks.append(part)
   for i,part in enumerate(chunks):
    message=header+f' • {i+1}/{len(chunks)}\n\n'+part+footer
    payload=json.dumps({'chat_id':os.environ['TELEGRAM_CHAT_ID'].strip(),'text':message}).encode()
    req=urllib.request.Request('https://api.telegram.org/bot'+secret+'/sendMessage',data=payload,headers={'Content-Type':'application/json'})
    with urllib.request.urlopen(req,timeout=25) as response:result=json.load(response)
    if not result.get('ok'):raise ValueError('telegram rejected')
    if i+1<len(chunks):time.sleep(2)
   # Optional illustrated cards, using Telegram HTML links to team crests.
   # Text report remains the reliable fallback.
   combo=top[:3]
   while len(combo)>=2 and math.prod(x[0]/100 for x in combo)<.8:combo=combo[:-1]
   if len(combo)>=2:
    estimate=math.prod(x[0]/100 for x in combo)*100
    report='💎 FOOTVISION AI — COMBINÉ PREMIUM\n'+today+'\n\n'+'\n\n'.join(fmt(x) for x in combo)+f'\n\nProbabilité théorique : {estimate:.2f} %\nHypothèse d’indépendance, modèle non calibré. Aucun gain garanti.'
    payload=json.dumps({'chat_id':os.environ['TELEGRAM_CHAT_ID'].strip(),'text':report}).encode()
    req=urllib.request.Request('https://api.telegram.org/bot'+secret+'/sendMessage',data=payload,headers={'Content-Type':'application/json'})
    with urllib.request.urlopen(req,timeout=25) as rr:
     if not json.load(rr).get('ok'):raise ValueError('combo rejected')
   # Render individual match posters with Pillow if available.
   try:from PIL import Image,ImageDraw,ImageFont
   except ImportError:
    import subprocess,sys
    subprocess.run([sys.executable,'-m','pip','install','--disable-pip-version-check','Pillow==11.3.0'],check=True,timeout=90)
    from PIL import Image,ImageDraw,ImageFont
   import io
   def font(n):
    try:return ImageFont.truetype('/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf',n)
    except OSError:return ImageFont.load_default(size=n)
   if len(combo)>=2:
    im=Image.new('RGB',(1000,1200),'#101018');d=ImageDraw.Draw(im);gold='#eac66a'
    d.rounded_rectangle((20,20,980,1180),radius=35,outline=gold,width=5)
    def ct(y,s,n,color=gold):d.text((500,y),s,font=font(n),fill=color,anchor='mt')
    ct(55,'FOOTVISION AI',64);ct(135,'COMBINE PREMIUM',38);ct(190,today,26,'white')
    for i,(p,name,market,league,hour) in enumerate(combo):
     y=245+i*225
     d.rounded_rectangle((45,y,955,y+205),radius=24,fill='#211c16',outline=gold,width=2)
     m=next(x for x in data['matches'] if x['match']==name and x['date']==today)
     for x,key in [(180,'home'),(820,'away')]:
      try:
       url=m.get(key+'_crest') or ''
       if not url.startswith('https://'):raise ValueError()
       with urllib.request.urlopen(url,timeout=8) as rr:logo=Image.open(io.BytesIO(rr.read(2000000))).convert('RGBA')
       logo.thumbnail((75,75));im.paste(logo,(x-logo.width//2,y+12),logo)
      except Exception:pass
      label=m.get(key,'');f=font(23)
      while d.textlength(label,font=f)>250 and f.size>12:f=font(f.size-1)
      d.text((x,y+95),label,font=f,fill='white',anchor='mt')
     ct(y+35,'VS',34);ct(y+90,hour+' Paris',22,'white');ct(y+145,market+'  |  '+str(p)+' %',35)
    ct(940,'PROBABILITE THEORIQUE',30);ct(980,f'{estimate:.2f} %',76)
    ct(1080,'Modele non calibre - independance supposee',23,'white');ct(1120,'Aucun gain garanti',23,'white')
    out=io.BytesIO();im.save(out,format='JPEG',quality=92)
    boundary='FootvisionComboBoundary'
    body=(f'--{boundary}\r\nContent-Disposition: form-data; name="chat_id"\r\n\r\n'+os.environ['TELEGRAM_CHAT_ID'].strip()+f'\r\n--{boundary}\r\nContent-Disposition: form-data; name="photo"; filename="combo.jpg"\r\nContent-Type: image/jpeg\r\n\r\n').encode()+out.getvalue()+f'\r\n--{boundary}--\r\n'.encode()
    req=urllib.request.Request('https://api.telegram.org/bot'+secret+'/sendPhoto',data=body,headers={'Content-Type':'multipart/form-data; boundary='+boundary})
    with urllib.request.urlopen(req,timeout=25) as rr:
     if not json.load(rr).get('ok'):raise ValueError('combo photo rejected')
   for p,name,market,league,hour in top:
    m=next(x for x in data['matches'] if x['match']==name and x['date']==today)
    im=Image.new('RGB',(1000,1000),'#101018');d=ImageDraw.Draw(im)
    gold='#eac66a'
    for k in range(12):d.rounded_rectangle((20+k,20+k,980-k,980-k),radius=35,outline=gold if k==0 else '#44351c')
    def center(y,s,n,color=gold):d.text((500,y),s,font=font(n),fill=color,anchor='mt')
    center(65,'FOOTVISION AI',64);center(145,'BLACK & GOLD EDITION',28)
    center(210,league,27,'white');center(255,today+'  |  '+hour+' Paris',25,'white')
    for x,key in [(250,'home'),(750,'away')]:
     try:
      url=m.get(key+'_crest','')
      if not url.startswith('https://'):raise ValueError()
      with urllib.request.urlopen(url,timeout=8) as rr:logo=Image.open(io.BytesIO(rr.read(2000000))).convert('RGBA')
      logo.thumbnail((180,180));im.paste(logo,(x-logo.width//2,320),logo)
     except Exception:d.ellipse((x-55,350,x+55,460),outline=gold,width=3)
     label=m.get(key,'');f=font(27)
     while d.textlength(label,font=f)>420 and f.size>12:f=font(f.size-1)
     d.text((x,530),label,font=f,fill='white',anchor='mt')
    center(380,'VS',65);d.rounded_rectangle((65,610,935,850),radius=30,fill='#211c16',outline=gold,width=3)
    center(635,market,43,'white');center(700,str(p)+' %',100)
    center(900,'Estimation statistique non calibree',25,'white');center(940,'Aucun gain garanti',22,'white')
    out=io.BytesIO();im.save(out,format='JPEG',quality=90)
    boundary='FootvisionCardBoundary'
    body=(f'--{boundary}\r\nContent-Disposition: form-data; name="chat_id"\r\n\r\n'+os.environ['TELEGRAM_CHAT_ID'].strip()+f'\r\n--{boundary}\r\nContent-Disposition: form-data; name="photo"; filename="match.jpg"\r\nContent-Type: image/jpeg\r\n\r\n').encode()+out.getvalue()+f'\r\n--{boundary}--\r\n'.encode()
    req=urllib.request.Request('https://api.telegram.org/bot'+secret+'/sendPhoto',data=body,headers={'Content-Type':'multipart/form-data; boundary='+boundary})
    with urllib.request.urlopen(req,timeout=25) as rr:
     if not json.load(rr).get('ok'):raise ValueError('photo rejected')
    time.sleep(2)
   self.send_response(200);self.end_headers();self.wfile.write(b'published')
  except Exception as e:
   print('Telegram publish failed:',type(e).__name__,flush=True);self.send_error(502)
 def do_GET(self):
  if self.path=='/health':
   self.send_response(200);self.end_headers();self.wfile.write(b'ok');return
  cards=[];errors=[];records=[]
  today=datetime.datetime.now(ZoneInfo('Europe/Paris')).date();end=today+datetime.timedelta(days=3)
  try:
   matches=api(f'matches?dateFrom={today}&dateTo={end}')['matches']
   tables={}
   for m in sorted(matches,key=lambda x:x['utcDate']):
    c=m['competition'];h=m['homeTeam'];a=m['awayTeam'];cid=c['code'];pred=None
    if m['status'] in ('TIMED','SCHEDULED') and cid in ('PL','PD','BL1','SA','FL1','DED','PPL','ELC','BSA','CL'):
     if cid not in tables:
      try:tables[cid]=[r for s in api(f'competitions/{cid}/standings')['standings'] if s['type']=='TOTAL' for r in s['table']]
      except Exception:tables[cid]=[]
     pred=rates(tables[cid],h['id'],a['id'])
    score=m.get('score',{}).get('fullTime') or {'home':None,'away':None};result='' if score['home'] is None else f" • {score['home']} - {score['away']}"
    title=escape(str(h['name'])+' — '+str(a['name']))
    logos=''.join('<img loading="lazy" width="32" height="32" alt="" src="'+escape(t['crest'],quote=True)+'">' for t in (h,a) if str(t.get('crest','')).startswith('https://'))
    local=datetime.datetime.fromisoformat(m['utcDate'].replace('Z','+00:00')).astimezone(ZoneInfo('Europe/Paris'))
    detail=escape(c['name']+' • '+local.strftime('%d/%m %H:%M')+' Paris • '+m['status']+result)
    labels=['1','N','2','+1,5 buts','+2,5 buts','BTTS','Score modal','1X','X2','12','-2,5 buts']
    body=''.join(f'<span>{k}<b>{v}{"%" if isinstance(v,int) else ""}</b></span>' for k,v in zip(labels,pred)) if pred else '<small>Pas de prévision disponible</small>'
    records.append(dict(home=h['name'],away=a['name'],home_crest=h.get('crest'),away_crest=a.get('crest'),match=title,league=c['name'],date=str(local.date()),hour=local.strftime('%H:%M'),status=m['status'],probabilities=dict(zip(labels,pred)) if pred else None))
    def club(t):
     crest=str(t.get('crest') or '')
     img='<img loading="lazy" alt="" src="'+escape(crest,quote=True)+'">' if crest.startswith('https://') else '<i>⚽</i>'
     return '<div class="club">'+img+'<strong>'+escape(t.get('shortName') or t['name'])+'</strong></div>'
    matchup=club(h)+'<div class="versus">VS</div>'+club(a)
    league_name=escape(c['name'],quote=True)
    cards.append(f'<article data-date="{local.date()}" data-league="{league_name}" data-max="{max(v for v in pred if isinstance(v,int)) if pred else 0}"><small>{detail}</small><div class="matchup">{matchup}</div><section>{body}</section></article>')
  except Exception as e:errors.append('Source indisponible : '+(str(e.code) if isinstance(e,urllib.error.HTTPError) else type(e).__name__))
  if self.path.split('?')[0]=='/api/predictions':
   self.send_response(503 if errors else 200);self.send_header('Content-Type','application/json');self.end_headers();self.wfile.write(json.dumps(dict(matches=records,errors=errors)).encode());return
  page='''<!doctype html><html lang="fr"><meta http-equiv="refresh" content="900"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>FOOTVISION AI</title><style>body{background:#091526;color:#e9f2ff;font:16px system-ui;margin:0 auto;max-width:900px;padding:20px}h1{color:#56e6a0}article{background:#14263c;border:1px solid #28435c;border-radius:16px;padding:16px;margin:12px 0}h2{font-size:19px}section{display:flex;flex-wrap:wrap;gap:8px}span{background:#203950;padding:10px;border-radius:9px;font-size:12px}b{display:block;color:#56e6a0;font-size:19px}select{background:#203950;color:white;border:1px solid #456;padding:10px;border-radius:8px}h2 img{vertical-align:middle;margin-right:5px;object-fit:contain}small,p{color:#b4c7db}button{background:#56e6a0;color:#092219;border:0;padding:12px;border-radius:10px;font-weight:bold}body{background:radial-gradient(ellipse at 15% 0%,#17634d 0%,transparent 35%),radial-gradient(ellipse at 90% 10%,#164e43 0%,transparent 35%),repeating-linear-gradient(105deg,transparent 0 90px,#ffffff05 91px 92px),#050e12;background-attachment:fixed}article{background:linear-gradient(145deg,#132d29,#09171e);border:1px solid #28644f;box-shadow:0 8px 24px #0005}h2 img{width:48px;height:48px;background:#ffffffed;border-radius:12px;padding:5px}h1{font-size:clamp(28px,6vw,48px);letter-spacing:2px;text-shadow:0 0 25px #36ff9970}span{background:#102e28;border:1px solid #23513f} .hero{position:relative;overflow:hidden;padding:32px 20px;border:1px solid #398a69;border-radius:24px;background:radial-gradient(ellipse at 50% 110%,#298452,transparent 65%),linear-gradient(160deg,#102d28,#061013);margin-bottom:20px}.hero:after{content:"";position:absolute;inset:0;pointer-events:none;background:repeating-linear-gradient(120deg,transparent 0 45px,#b6ffdd08 46px 48px)}.hero small{color:#8df9c1}.hero h1{margin:8px 0}.hero p{letter-spacing:3px;font-size:12px} .matchup{display:grid;grid-template-columns:minmax(0,1fr) 40px minmax(0,1fr);align-items:center;text-align:center;gap:8px;margin:20px 0}.club{display:flex;flex-direction:column;align-items:center;gap:10px;overflow-wrap:anywhere}.club img{width:64px;height:64px;object-fit:contain;background:#fff;border-radius:14px;padding:8px}.club strong{font-size:15px}.versus{color:#8df9c1;font-weight:900;font-size:18px}article{border-color:#388a65;background:linear-gradient(145deg,#173b30,#081b18)}section span{flex:1 0 18%;text-align:center}section span b{font-size:21px}</style><div class="hero"><small>⚽ MATCH INTELLIGENCE</small><h1>FOOTVISION AI <small>V4</small></h1><p>ANALYSE • FOOTBALL • STATISTIQUES</p></div><p>Football • Modèle statistique Poisson • Données Football-Data.org</p><button onclick="location.reload()">Actualiser</button> <label><input type="checkbox" id="threshold"> Au moins un marché ≥ 70 %</label><div style="margin-top:12px;display:flex;flex-wrap:wrap;gap:8px"><select id="day"><option value="">Toutes les dates</option></select><select id="league"><option value="">Tous les championnats</option></select><button id="sort">Trier par probabilité</button></div><p>Estimations non calibrées, fondées sur les buts moyens de la saison. Aucun gain garanti.</p>'''+''.join('<p>'+e+'</p>' for e in errors)+(''.join(cards) or '<p>Aucun match disponible.</p>')+'''<script>const cards=[...document.querySelectorAll('article')],day=document.querySelector('#day'),league=document.querySelector('#league'),threshold=document.querySelector('#threshold');for(const [el,key] of [[day,'date'],[league,'league']])for(const v of [...new Set(cards.map(a=>a.dataset[key]))].sort())el.add(new Option(v,v));function filter(){cards.forEach(a=>a.hidden=(day.value&&a.dataset.date!==day.value)||(league.value&&a.dataset.league!==league.value)||(threshold.checked&&Number(a.dataset.max)<70))}for(const el of [day,league,threshold])el.onchange=filter;document.querySelector('#sort').onclick=()=>cards.sort((a,b)=>Number(b.dataset.max)-Number(a.dataset.max)).forEach(a=>document.body.appendChild(a));</script></html>'''
  self.send_response(200 if not errors else 503);self.send_header('Content-Type','text/html; charset=utf-8');self.end_headers();self.wfile.write(page.encode())
if __name__=='__main__':
 assert predict(1,1)[0]==predict(1,1)[2]
 assert abs(predict(1,1)[4]+predict(1,1)[10]-100)<=1
 server=ThreadingHTTPServer(('0.0.0.0',int(os.getenv('PORT','10000'))),Handler)
 def test_publish():
  now=datetime.datetime.now(ZoneInfo('Europe/Paris'))
  if now.date()!=datetime.date(2026,12,8) and now.hour!=8:return
  try:
   req=urllib.request.Request('http://127.0.0.1:'+str(server.server_port)+'/api/telegram/publish',data=b'',headers={'Authorization':'Bearer '+os.environ['TELEGRAM_BOT_TOKEN'].strip()})
   with urllib.request.urlopen(req,timeout=180) as response:print('Telegram test:',response.status,flush=True)
  except Exception as e:print('Telegram test failed:',type(e).__name__,flush=True)
 threading.Thread(target=test_publish,daemon=True).start()
 server.serve_forever()
