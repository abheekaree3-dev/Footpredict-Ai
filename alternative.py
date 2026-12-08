import json,urllib.request,math,os,time
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from html import escape
from datetime import datetime,timezone
CACHE={}
def load(league,season):
 key=(league,season)
 if key in CACHE and time.time()-CACHE[key][0]<1800:return CACHE[key][1]
 with urllib.request.urlopen(f'https://api.openligadb.de/getmatchdata/{league}/{season}',timeout=15) as r: data=json.load(r)
 CACHE[key]=(time.time(),data)
 return data
def probabilities(h,a):
 e=1/(1+10**((a-h-65)/400))
 d=.26*math.exp(-abs(h-a)/600)
 return ((1-d)*e,d,(1-d)*(1-e))
def analyze(matches):
 ratings={}; counts={}; predictions=[]; losses=[]
 for m in sorted(matches,key=lambda m:m['matchDateTimeUTC']):
  h=m['team1']['teamId'];a=m['team2']['teamId']
  rh=ratings.get(h,1500);ra=ratings.get(a,1500)
  p=probabilities(rh,ra)
  ready=min(counts.get(h,0),counts.get(a,0))>=5
  if m['matchIsFinished']:
   result=next((x for x in m['matchResults'] if x['resultTypeID']==2),None)
   if result is None:continue
   g1,g2=result['pointsTeam1'],result['pointsTeam2']
   outcome=0 if g1>g2 else 2 if g1<g2 else 1
   if ready:losses.append(sum((v-(i==outcome))**2 for i,v in enumerate(p)))
   expected=p[0]+p[1]/2
   change=24*([1,.5,0][outcome]-expected)
   ratings[h]=rh+change;ratings[a]=ra-change
   counts[h]=counts.get(h,0)+1;counts[a]=counts.get(a,0)+1
  elif ready:predictions.append((m,p))
 return predictions,losses
class Handler(BaseHTTPRequestHandler):
 def do_HEAD(self):
  self.send_response(200);self.send_header('Content-Type','text/html; charset=utf-8');self.end_headers()
 def do_GET(self):
  if self.path=='/health':
   self.send_response(200);self.end_headers();self.wfile.write(b'ok');return
  year=datetime.now(timezone.utc).year-(datetime.now(timezone.utc).month<7)
  rows=[];stats=[];errors=[];records=[]
  for league in ('bl1','bl2'):
   try:
    predictions,losses=analyze(load(league,year-1)+load(league,year))
    if losses:stats.append(f'{league}: {len(losses)} matchs évalués chronologiquement, Brier moyen {sum(losses)/len(losses):.3f}')
    for m,p in predictions:
     name=escape(m['team1']['teamName']+' — '+m['team2']['teamName'])
     date=escape(m['matchDateTimeUTC'][:10])
     records.append(dict(match=name,date=date,league=league,probabilities=dict(zip(['1','N','2'],[round(v*100,2) for v in p]))))
     rows.append(f'<article data-p="{max(p)*100:.2f}" data-l="{league}"><small>{date} UTC · {league}</small><h3>{name}</h3>1 : {p[0]:.1%} · N : {p[1]:.1%} · 2 : {p[2]:.1%}</article>')
   except Exception as e:errors.append(league+': '+type(e).__name__)
  if self.path.split('?')[0]=='/api/predictions':
   self.send_response(503 if len(errors)==2 else 200);self.send_header('Content-Type','application/json');self.end_headers();self.wfile.write(json.dumps(dict(matches=records,stats=stats,errors=errors)).encode());return
  page='''<!doctype html><html lang="fr"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>FOOTRATING</title><style>body{background:#101820;color:#eee;font:16px system-ui;max-width:800px;margin:auto;padding:20px}article{padding:16px;background:#243440;margin:10px 0;border-radius:12px}h1{color:#65dfba}input,select{font-size:16px}</style><h1>FOOTRATING</h1><p>Modèle Elo indépendant · OpenLigaDB · Allemagne uniquement. Pas de Ligue des champions. Probabilités non calibrées, aucun gain garanti.</p><label>Championnat <select id="l"><option value="">Tous</option><option>bl1</option><option>bl2</option></select></label> <label>Minimum <input id="p" type="number" min="0" max="100" value="0"> %</label>'''
  page+='<p>'+escape(' | '.join(stats+errors))+'</p>'+(''.join(rows) or '<p>Aucune prévision disponible.</p>')
  page+="""<script>function f(){document.querySelectorAll('article').forEach(a=>a.hidden=(l.value&&a.dataset.l!==l.value)||+a.dataset.p<+p.value)}l.onchange=f;p.oninput=f;</script></html>"""
  self.send_response(503 if len(errors)==2 else 200);self.send_header('Content-Type','text/html; charset=utf-8');self.end_headers();self.wfile.write(page.encode())
if __name__=='__main__':
 assert abs(sum(probabilities(1500,1500))-1)<1e-10
 ThreadingHTTPServer(('0.0.0.0',int(os.getenv('PORT','10000'))),Handler).serve_forever()
