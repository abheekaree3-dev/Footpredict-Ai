from zoneinfo import ZoneInfo
import threading,hmac,os,json,urllib.request,urllib.error,math,time,datetime
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from html import escape,unescape
cache={}
publish_lock=threading.Lock()
published_days=set()
PARIS=ZoneInfo('Europe/Paris')

OUTCOME_LABELS={'1':'Victoire domicile','N':'Match nul','2':'Victoire extérieur'}
OUTCOME_CODES={label.casefold():code for code,label in OUTCOME_LABELS.items()}
OUTCOME_CODES.update({'victoire extérieure':'2','x':'N'})
def settle_pick(market, home, away):
 market=OUTCOME_CODES.get(str(market).strip().casefold(),market)
 return {'1':home>away,'N':home==away,'2':home<away,'+1,5 buts':home+away>=2,'+2,5 buts':home+away>=3,'BTTS':home>0 and away>0,'1X':home>=away,'X2':home<=away,'12':home!=away,'-2,5 buts':home+away<=2}.get(market)
def archived_probability(pick):
 for key in ('prob','probability','p'):
  p=pick.get(key)
  if type(p) in (int,float) and math.isfinite(p) and 0<=p<=100:return p
 return None

def calibrated_probability(p, band):
 # Conservative empirical correction; never extrapolate from sparse bins.
 n=band.get('n',0)
 if n<50:return p
 observed=band.get('observed_rate')
 expected=band.get('mean_probability')
 if not all(type(x) in (int,float) and math.isfinite(x) and 0<=x<=1 for x in (observed,expected)):return p
 delta=max(-.08,min(.08,(observed-expected)*n/(n+100)))
 return max(0,min(100,round(p+100*delta,1)))

assert calibrated_probability(80,{'n':10})==80
assert calibrated_probability(80,{'n':100,'observed_rate':.6,'mean_probability':.8})==72

def load_calibration():
 key='calibration_model'
 now=time.time()
 cached=cache.get(key)
 if cached and now-cached[0]<3600:return cached[1]
 model={}
 today=datetime.datetime.now(PARIS).date()
 for offset in range(1,8):
  day=str(today-datetime.timedelta(days=offset))
  url='https://raw.githubusercontent.com/abheekaree3-dev/Footpredict-Ai/footvision-telegram-state/telegram-state/'+day+'-calibration-30d.json'
  try:
   with urllib.request.urlopen(url,timeout=3) as response:report=json.load(response)
   if report.get('date')==day and isinstance(report.get('markets'),dict):
    model=report['markets'];break
  except Exception:continue
 cache[key]=(now,model)
 return model

def calibrated_market(p,market,model):
 band=model.get(market,{}).get(str(min(90,int(p)//10*10)),{})
 return round(calibrated_probability(p,band))

def calibration_report(samples):
 # Only archived, pre-match probabilities with confirmed outcomes.
 groups={}
 for p,won in samples:
  if type(p) not in (int,float) or not 0<=p<=100 or type(won) is not bool:continue
  band=min(90,int(p)//10*10)
  g=groups.setdefault(band,[0,0,0.0,0.0])
  g[0]+=1;g[1]+=int(won);g[2]+=p/100;g[3]+=(p/100-int(won))**2
 return {str(k):dict(n=v[0],wins=v[1],mean_probability=round(v[2]/v[0],4),observed_rate=round(v[1]/v[0],4),brier=round(v[3]/v[0],4),sufficient=v[0]>=50) for k,v in sorted(groups.items())}
football_request_lock=threading.Lock()
football_retry_at=0
def api(path):
 global football_retry_at
 with football_request_lock:
  t=time.monotonic()
  old=cache.get(path)
  if old and t-old[0]<(21600 if '/scorers?' in path else 900):return old[1]
  def fallback(error):
   if old and '/scorers?' in path and t-old[0]<21600:return old[1]
   raise error
  if t<football_retry_at:
   return fallback(urllib.error.HTTPError('',429,'Quota cooldown',None,None))
  req=urllib.request.Request('https://api.football-data.org/v4/'+path,headers={'X-Auth-Token':os.environ['FOOTBALL_DATA_TOKEN'].strip()})
  try:
   with urllib.request.urlopen(req,timeout=5 if '/scorers?' in path else 12) as r:d=json.load(r)
  except urllib.error.HTTPError as e:
   if e.code!=429:raise
   retry=(e.headers or {}).get('Retry-After','60')
   football_retry_at=time.monotonic()+max(60,int(retry) if str(retry).isdigit() else 60)
   return fallback(e)
  cache[path]=(time.monotonic(),d)
  return d
def predict(h,a,score_rho=-.08):
 p=lambda l,k:math.exp(-l)*l**k/math.factorial(k)
 # Conservative Dixon-Coles correction; rho is provisional, not fitted.
 rho=max(-.95/max(h,a,.15),min(score_rho,.95/max(h*a,1.0)))
 def tau(i,j):
  if i==0 and j==0:return 1-h*a*rho
  if i==0 and j==1:return 1+h*rho
  if i==1 and j==0:return 1+a*rho
  if i==1 and j==1:return 1-rho
  return 1.0
 scores=[(i,j,p(h,i)*p(a,j)*tau(i,j)) for i in range(12) for j in range(12)]
 total=sum(v for i,j,v in scores)
 pct=lambda f:round(100*sum(v for i,j,v in scores if f(i,j))/total)
 best=max(scores,key=lambda x:x[2])
 outcomes=[100*sum(v for i,j,v in scores if f(i,j))/total for f in (lambda i,j:i>j,lambda i,j:i==j,lambda i,j:i<j)]
 rounded=[math.floor(x) for x in outcomes]
 for k in sorted(range(3),key=lambda k:outcomes[k]-rounded[k],reverse=True)[:100-sum(rounded)]:rounded[k]+=1
 if h==a:
  side=round((outcomes[0]+outcomes[2])/2);rounded=[side,100-2*side,side]
 return [*rounded,pct(lambda i,j:i+j>1),pct(lambda i,j:i+j>2),pct(lambda i,j:i>0 and j>0),f'{best[0]}-{best[1]}',100-rounded[2],100-rounded[0],100-rounded[1],100-pct(lambda i,j:i+j>2),[(f'{i}-{j}',round(100*v/total,1)) for i,j,v in sorted(scores,key=lambda x:x[2],reverse=True)[:3]],{'home_mean':round(sum(i*v for i,j,v in scores)/total,3),'away_mean':round(sum(j*v for i,j,v in scores)/total,3)}]
def recent_form(matches, cutoff):
 form={};seen=set()
 for m in sorted(matches,key=lambda x:x.get('utcDate',''),reverse=True):
  if m.get('status')!='FINISHED' or m.get('utcDate','')>=cutoff:continue
  score=m.get('score',{}).get('fullTime') or {}
  h,a=score.get('home'),score.get('away')
  if type(h) is not int or type(a) is not int or min(h,a)<0:continue
  match_key=m.get('id')
  if match_key is not None:
   if match_key in seen:continue
   seen.add(match_key)
  for side,gf,ga in [('homeTeam',h,a),('awayTeam',a,h)]:
   tid=m.get(side,{}).get('id')
   if tid is not None and len(form.setdefault(tid,[]))<10:form[tid].append((gf,ga))
 return form

def learn_home_advantage(matches,cutoff):
 # Fit a regularized home/away scoring ratio on completed games only.
 home=away=0; n=0
 for m in matches:
  if m.get('status')!='FINISHED' or m.get('utcDate','')>=cutoff:continue
  score=m.get('score',{}).get('fullTime') or {}
  h,a=score.get('home'),score.get('away')
  if type(h) is not int or type(a) is not int:continue
  home+=h;away+=a;n+=1
 if n<50:return 1.1,.9
 ratio=max(.8,min(1.6,(home+55)/(away+45)))
 return 2*ratio/(1+ratio),2/(1+ratio)

def elo_ratings(matches,cutoff):
 ratings={}; counts={}
 for m in sorted(matches,key=lambda x:x.get('utcDate','')):
  if m.get('status')!='FINISHED' or m.get('utcDate','')>=cutoff:continue
  score=m.get('score',{}).get('fullTime') or {}
  hg,ag=score.get('home'),score.get('away')
  h,a=m.get('homeTeam',{}).get('id'),m.get('awayTeam',{}).get('id')
  if h is None or a is None or type(hg) is not int or type(ag) is not int:continue
  rh,ra=ratings.get(h,1500),ratings.get(a,1500)
  expected=1/(1+10**((ra-rh-55)/400))
  delta=20*((1 if hg>ag else .5 if hg==ag else 0)-expected)
  ratings[h],ratings[a]=rh+delta,ra-delta
  counts[h]=counts.get(h,0)+1;counts[a]=counts.get(a,0)+1
 return {t:r for t,r in ratings.items() if counts[t]>=5}

DOMESTIC_CODES={'PL','PD','BL1','SA','FL1','DED','PPL','ELC','BSA','CL'}
history_lock=threading.Lock()
history_windows={}
history_next=0
history_width=7
history_status='not_loaded'

def history_features(today):
 # Refill one small bounded window per 90 seconds instead of a 90-day request.
 global history_next,history_width,history_status
 t=time.monotonic()
 earliest=today-datetime.timedelta(days=56)
 with history_lock:
  for key in list(history_windows):
   if key[1]<=earliest:del history_windows[key]
  covered={lo+datetime.timedelta(days=i) for (lo,hi) in history_windows for i in range((hi-lo).days)}
  first=today-datetime.timedelta(days=1)
  while first in covered and first>=earliest:first-=datetime.timedelta(days=1)
  if t>=history_next and first>=earliest:
   history_next=t+90
   hi=first+datetime.timedelta(days=1)
   lo=max(earliest,hi-datetime.timedelta(days=history_width))
   try:
    rows=api(f'matches?dateFrom={lo}&dateTo={hi}')['matches']
    if not isinstance(rows,list):raise ValueError('invalid history envelope')
    rows=[m for m in rows if isinstance(m,dict) and m.get('status')=='FINISHED'
          and isinstance(m.get('utcDate'),str) and str(lo)<=m['utcDate'][:10]<str(hi)
          and type((m.get('score',{}).get('fullTime') or {}).get('home')) is int
          and type((m.get('score',{}).get('fullTime') or {}).get('away')) is int
          and m.get('id') is not None]
    history_windows[(lo,hi)]=rows
    history_status='available'
    print('Domestic history window:',lo,hi,'status=200','finished=',len(rows),flush=True)
   except Exception as e:
    code=getattr(e,'code',type(e).__name__)
    history_status=str(code)
    print('Domestic history window:',lo,hi,'status=',code,flush=True)
    if code in (400,413,422) and history_width==7:history_width=3
    elif code!=429:history_next=t+1200
  match_map={m['id']:m for rows in history_windows.values() for m in rows if str(earliest)<=m['utcDate'][:10]<str(today)}
  days=len({lo+datetime.timedelta(days=i) for (lo,hi) in history_windows
            for i in range((hi-lo).days) if earliest<=lo+datetime.timedelta(days=i)<today})
  status=history_status
 by_code={}
 for m in match_map.values():
  if m.get('competition',{}).get('code') in DOMESTIC_CODES:by_code.setdefault(m['competition']['code'],[]).append(m)
 return ({k:(recent_form(v,str(today)),elo_ratings(v,str(today)),fit_goal_model(v,str(today)),fit_score_rho(v,str(today))) for k,v in by_code.items()},
         dict(status=status,days_covered=days,finished_matches=len(match_map)))

model_reports={}
def fit_goal_model(matches,cutoff):
 # Regularized Poisson regression with chronological holdout.
 games=[]
 for m in sorted(matches,key=lambda x:x.get('utcDate','')):
  if m.get('status')!='FINISHED' or m.get('utcDate','')>=cutoff:continue
  q=m.get('score',{}).get('fullTime') or {}
  h,a=q.get('home'),q.get('away')
  if type(h) is int and type(a) is int:
   games.append((m['homeTeam']['id'],m['awayTeam']['id'],h,a))
 key=tuple(sorted({str(t) for h,a,x,y in games for t in (h,a)}))
 if len(games)<100:
  if key:model_reports[key]=dict(total=len(games),tested=0,accepted=False)
  return None
 split=int(len(games)*.8)
 train,test=games[:split],games[split:]
 attack={};defense={};bias=[math.log(1.4),math.log(1.1)]
 def rate(t,o,i):
  return math.exp(max(-2,min(1.6,bias[i]+attack.get(t,0)+defense.get(o,0))))
 for epoch in range(35):
  for h,a,x,y in train:
   for t,o,i,g in ((h,a,0,x),(a,h,1,y)):
    err=g-rate(t,o,i)
    bias[i]+=.003*err
    attack[t]=attack.get(t,0)+.012*(err-.12*attack.get(t,0))
    defense[o]=defense.get(o,0)+.012*(err-.12*defense.get(o,0))
 def loss(g,l):return l-g*math.log(l)
 base=[max(.1,sum(m[i+2] for m in train)/len(train)) for i in range(2)]
 fitted=sum(loss(x,rate(h,a,0))+loss(y,rate(a,h,1)) for h,a,x,y in test)
 naive=sum(loss(x,base[0])+loss(y,base[1]) for h,a,x,y in test)
 model_reports[key]=dict(total=len(games),tested=len(test),accepted=fitted<naive,ml_loss=round(fitted/(2*len(test)),4),reference_loss=round(naive/(2*len(test)),4))
 if fitted>=naive:return None
 return (attack,defense,bias)

def fit_score_rho(matches,cutoff):
 # Compare low-score correction on chronological, pre-match rate estimates.
 rows=[]; teams={}
 for m in sorted(matches,key=lambda q:q.get('utcDate','')):
  if m.get('status')!='FINISHED' or m.get('utcDate','')>=cutoff:continue
  try:
   h,a=m['homeTeam']['id'],m['awayTeam']['id'];g=m['score']['fullTime'];x,y=g['home'],g['away']
   if type(x) is not int or type(y) is not int or min(x,y)<0:continue
   hn,hf,ha=teams.get(h,(0,0,0));an,af,aa=teams.get(a,(0,0,0))
   lh=(hf+8*1.35)/(hn+8)*(aa+8*1.35)/(an+8)/1.35*1.1
   la=(af+8*1.35)/(an+8)*(ha+8*1.35)/(hn+8)/1.35*.9
   if min(hn,an)>=3:rows.append((max(.15,min(5,lh)),max(.15,min(5,la)),x,y))
   teams[h]=(hn+1,hf+x,ha+y);teams[a]=(an+1,af+y,aa+x)
  except (KeyError,TypeError):continue
 if len(rows)<100:return dict(rho=-.08,sample=len(rows),tested=0,accepted=False)
 split=int(len(rows)*.8)
 def loss(batch,r):
  result=0.0
  for h,a,x,y in batch:
   rho=max(-.95/max(h,a,.15),min(r,.95/max(h*a,1.0)))
   tau={(0,0):1-h*a*rho,(0,1):1+h*rho,(1,0):1+a*rho,(1,1):1-rho}.get((x,y),1.0)
   result-=math.log(tau)
  return result/len(batch)
 candidate=min((-.12,-.08,-.04,0,.04,.08),key=lambda r:loss(rows[:split],r))
 base=loss(rows[split:],-.08);test=loss(rows[split:],candidate)
 accepted=test<base-.002
 return dict(rho=candidate if accepted else -.08,sample=len(rows),tested=len(rows)-split,accepted=accepted,holdout_delta=round(base-test,5))
def venue_profile(rows,team_id):
 row=next((x for x in (rows or []) if x.get('team',{}).get('id')==team_id and x.get('playedGames',0)>0),None)
 if not row:return None
 n=row['playedGames']
 return dict(matches=n,goals_for=row['goalsFor'],goals_against=row['goalsAgainst'],goals_for_per_match=round(row['goalsFor']/n,2),goals_against_per_match=round(row['goalsAgainst']/n,2))
def form_profile(recent):
 recent=list(recent or [])[:10]
 return dict(matches=len(recent),wins=sum(gf>ga for gf,ga in recent),draws=sum(gf==ga for gf,ga in recent),losses=sum(gf<ga for gf,ga in recent),goals_for=sum(gf for gf,ga in recent),goals_against=sum(ga for gf,ga in recent),last_results=[dict(for_goals=gf,against_goals=ga,outcome='V' if gf>ga else 'N' if gf==ga else 'D') for gf,ga in recent])
def blend_recent(overall,recent):
 recent=list(recent or [])[:10]
 if len(recent)<3:return overall
 weights=[0.86**i for i in range(len(recent))]
 strength=min(.38,.04*len(recent))
 return tuple((1-strength)*prior+strength*sum(w*min(6,max(0,g[j])) for w,g in zip(weights,recent))/sum(weights) for j,prior in enumerate(overall))
def scorer_probability(goals,appearances,team_expected,season_rate):
 if type(goals) is not int or type(appearances) is not int or appearances<5 or goals<1:return None
 rate=(goals+5*.25)/(appearances+5)
 if season_rate>0:rate*=max(.60,min(1.40,team_expected/season_rate))
 rate=max(0,min(rate,team_expected))
 return round(100*(1-math.exp(-rate)))
def rates(rows,home,away,home_rows=None,away_rows=None,form=None,elo=None,home_advantage=(1.1,.9),learned=None,score_rho=-.08):
 valid=[x for x in rows if x['playedGames']>=5]
 if len(valid)<6:return None
 baseline=sum(x['goalsFor'] for x in valid)/sum(x['playedGames'] for x in valid)
 if baseline<=0:return None
 def team(t,split):
  r=next((x for x in valid if x['team']['id']==t),None)
  if not r:return None
  n=r['playedGames']
  overall=((r['goalsFor']+8*baseline)/(n+8),(r['goalsAgainst']+8*baseline)/(n+8))
  v=next((x for x in (split or []) if x['team']['id']==t and x['playedGames']>=4),None)
  if v:
   k=v['playedGames']
   overall=tuple((v[key]+8*prior)/(k+8) for key,prior in zip(('goalsFor','goalsAgainst'),overall))
  recent=(form or {}).get(t,[])
  return blend_recent(overall,recent),bool(v)
 hr,ar=team(home,home_rows),team(away,away_rows)
 if not hr or not ar:return None
 h,home_split=hr;a,away_split=ar
 # Modest Elo adjustment; avoid double counting team strength.
 shift=0
 if elo and home in elo and away in elo:
  shift=max(-.15,min(.15,(elo[home]-elo[away])/1000))
 lh=h[0]*a[1]/baseline*(1 if home_split else home_advantage[0])*math.exp(shift)
 la=a[0]*h[1]/baseline*(1 if away_split else home_advantage[1])*math.exp(-shift)
 if learned:
  attack,defense,bias=learned
  if all(t in attack and t in defense for t in (home,away)):
   lh=.8*lh+.2*math.exp(max(-2,min(1.6,bias[0]+attack[home]+defense[away])))
   la=.8*la+.2*math.exp(max(-2,min(1.6,bias[1]+attack[away]+defense[home])))
 return predict(max(.15,min(5,lh)),max(.15,min(5,la)),score_rho)
EUROPE=[('uefa.europa','EL','UEFA Europa League'),('uefa.europa.conf','ECL','UEFA Conference League'),('eng.fa','ESFA','FA Cup'),('eng.league_cup','ESLC','Coupe de la Ligue anglaise'),('eng.3','ESL1','League One'),('eng.4','ESL2','League Two'),('esp.copa_del_rey','ESCDR','Coupe du Roi'),('ita.coppa_italia','ESCI','Coupe d’Italie'),('ger.dfb_pokal','ESDFB','Coupe d’Allemagne'),('fra.coupe_de_france','ESCDF','Coupe de France'),('ned.knvb_beker','ESKNVB','Coupe des Pays-Bas'),('sco.1','ESSCO','Premiership écossaise'),('bel.1','ESBEL','Belgique'),('tur.1','ESTUR','Turquie')]
espn_request_lock=threading.Lock()
espn_inflight={}

def espn_json(path, ttl):
 key='espn:'+path
 with espn_request_lock:
  lock=espn_inflight.setdefault(key,threading.Lock())
 with lock:
  entry=cache.get(key)
  if entry and time.time()-entry[0]<entry[2]:return entry[1]
  try:
   url='https://site.api.espn.com'+path
   req=urllib.request.Request(url,headers={'Accept':'application/json'})
   with urllib.request.urlopen(req,timeout=6) as rr:value=json.load(rr)
   cache[key]=(time.time(),value,ttl)
   return value
  except (OSError,ValueError) as e:
   print('European source unavailable:',path,type(e).__name__,getattr(e,'code',''),flush=True)
   if getattr(e,'code',None)==400 and '/scoreboard?' in path:
    slug=path.split('/soccer/',1)[-1].split('/',1)[0]
    if slug=='ned.knvb_beker':cache['espn-unsupported:'+slug]=time.monotonic()+3600
   previous=entry[1] if entry and time.time()-entry[0]<ttl*2 else {}
   cache[key]=(time.time(),previous,120)
   return previous

CUP_LEAGUES={'eng.fa':['eng.1','eng.2','eng.3','eng.4','eng.5'],'eng.league_cup':['eng.1','eng.2','eng.3','eng.4'],'esp.copa_del_rey':['esp.1','esp.2'],'ita.coppa_italia':['ita.1','ita.2'],'ger.dfb_pokal':['ger.1','ger.2','ger.3'],'fra.coupe_de_france':['fra.1','fra.2'],'ned.knvb_beker':['ned.1','ned.2']}
def league_rows(slug,season):
 table=espn_json(f'/apis/v2/sports/soccer/{slug}/standings?season={season}',21600)
 rows=[]
 for group in table.get('children',[]):
  for r in group.get('standings',{}).get('entries',[]):
   try:
    stats={a['name']:a.get('value') for a in r['stats']}
    rows.append(dict(team=dict(id=str(r['team']['id'])),playedGames=stats['gamesPlayed'],goalsFor=stats['pointsFor'],goalsAgainst=stats['pointsAgainst']))
   except (KeyError,TypeError):continue
 return rows
def cup_prediction(home,away,leagues,form):
 # Cross-division estimates use regularized league-relative rates and a provisional tier adjustment.
 for rows in leagues:
  p=rates(rows,home,away,form=form)
  if p is not None:return p
 def profile(t):
  for tier,rows in enumerate(leagues):
   valid=[r for r in rows if r['playedGames']>=5]
   if len(valid)<6:continue
   base=sum(r['goalsFor'] for r in valid)/sum(r['playedGames'] for r in valid)
   if base<=0:continue
   for r in valid:
    if r['team']['id']==t:
     n=r['playedGames']
     return tier,(r['goalsFor']+8*base)/(n+8)/base,(r['goalsAgainst']+8*base)/(n+8)/base,base
 h,a=profile(home),profile(away)
 if not h or not a:return None
 base=(h[3]+a[3])/2
 shift=max(-.55,min(.55,.18*(a[0]-h[0])))
 return predict(max(.15,min(5,base*h[1]*a[2]*1.1*math.exp(shift))),max(.15,min(5,base*a[1]*h[2]*.9*math.exp(-shift))))
FR_RULES_SOURCE='https://ressources.anj.fr/sport/competitions_sportives_support_paris_autorises.pdf#page=16'
FR_RULES_CHECKED='2026-12-24'
FR_VERIFIED_COMPETITIONS={'PL','ELC','FL1','PD','BL1','SA','PPL','ESLC','ESBEL','ESSCO'}
FR_FROM_ROUND_OF_16={'round-of-16','quarterfinals','quarter-finals','semifinals','semi-finals','final','finals'}
FR_EARLY_CUP_ROUNDS={'qualifying','preliminary-round','first-round','second-round'}
FR_ELIGIBLE_ROUNDS={
 'ESFA':FR_FROM_ROUND_OF_16 | {'third-round','third-round-proper','fourth-round','fifth-round','round-of-32'},
 'ESCDR':FR_FROM_ROUND_OF_16 | {'round-of-32'},
 'ESCI':FR_FROM_ROUND_OF_16,
 # A generic qualification stage is ambiguous; keep it unverified.
 'ECL':FR_FROM_ROUND_OF_16 | {'league-phase','group-stage','knockout-round-playoffs',
                             'knockout-phase-play-offs','knockout-round-play-offs'},
}
FR_OUTSIDE_ROUNDS={
 'ESFA':FR_EARLY_CUP_ROUNDS | {'first-round-proper','second-round-proper'},
 'ESCDR':FR_EARLY_CUP_ROUNDS,
 'ESCI':FR_EARLY_CUP_ROUNDS | {'round-of-64','round-of-32'},
 'ECL':{'first-qualifying-round-main-path','main-path-first-qualifying-round'},
}
def fr_eligibility(code,round_slug=None):
 # This is competition/round eligibility only, never sportsbook availability.
 status='not_verified'
 stage=str(round_slug or '').strip().lower()
 if code in FR_VERIFIED_COMPETITIONS or stage in FR_ELIGIBLE_ROUNDS.get(code,()):
  status='eligible_competition'
 elif stage in FR_OUTSIDE_ROUNDS.get(code,()):
  status='outside_eligible_round'
 return dict(status=status,operator_status='not_verified',checked_on=FR_RULES_CHECKED,source=FR_RULES_SOURCE)

def european_matches(today,end):
 from concurrent.futures import ThreadPoolExecutor
 result=[]
 days=[today+datetime.timedelta(days=n) for n in range((end-today).days+1)]
 season=today.year if today.month>=7 else today.year-1
 scoreboard=[(slug,day) for slug,_,_ in EUROPE if cache.get('espn-unsupported:'+slug,0)<time.monotonic() for day in days]
 def day_events(spec):
  slug,day=spec
  path=f'/apis/site/v2/sports/soccer/{slug}/scoreboard?dates={day:%Y%m%d}'
  return spec,espn_json(path,300 if day==today else 43200).get('events',[])
 with ThreadPoolExecutor(max_workers=6) as pool:
  schedules=dict(pool.map(day_events,scoreboard))
 for slug,code,name in EUROPE:
  events={e['id']:e for day in days for e in schedules.get((slug,day),[]) if isinstance(e,dict) and 'id' in e}
  if not events:continue
  rows=[]
  table=espn_json(f'/apis/v2/sports/soccer/{slug}/standings?season={season}',1800)
  for group in table.get('children',[]):
   for r in group.get('standings',{}).get('entries',[]):
    try:
     stats={a['name']:a.get('value') for a in r['stats']}
     rows.append(dict(team=dict(id=str(r['team']['id'])),playedGames=stats['gamesPlayed'],goalsFor=stats['pointsFor'],goalsAgainst=stats['pointsAgainst']))
    except (KeyError,TypeError):continue
  history=[]
  # Single-date scoreboard queries match the working fixture endpoint.
  def history_day(day):
   return espn_json(f'/apis/site/v2/sports/soccer/{slug}/scoreboard?dates={day:%Y%m%d}',86400).get('events',[])
  historical_days=[today-datetime.timedelta(days=n) for n in range(1,29)]
  with ThreadPoolExecutor(max_workers=4) as pool:
   data={'events':[event for batch in pool.map(history_day,historical_days) for event in batch]}
  seen=set()
  for event in data.get('events',[]):
   try:
    if event['id'] in seen or event['status']['type']['name'] not in ('STATUS_FINAL','STATUS_FULL_TIME'):continue
    cs=event['competitions'][0]['competitors']
    hh=next(t for t in cs if t['homeAway']=='home')
    aa=next(t for t in cs if t['homeAway']=='away')
    history.append(dict(status='FINISHED',utcDate=event['date'],homeTeam=dict(id=str(hh['team']['id'])),awayTeam=dict(id=str(aa['team']['id'])),score=dict(fullTime=dict(home=int(hh['score']),away=int(aa['score'])))))
    seen.add(event['id'])
    if slug in ('eng.3','eng.4','sco.1','bel.1','tur.1'):
     day=datetime.datetime.fromisoformat(event['date'].replace('Z','+00:00')).astimezone(PARIS).date()
     with archive_lock:espn_final_scores[(str(day),'espn-'+str(event['id']))]=(int(hh['score']),int(aa['score']))
   except (KeyError,ValueError,TypeError,IndexError,StopIteration):continue
  form=recent_form(history,str(today))
  with ThreadPoolExecutor(max_workers=4) as pool:
   cup_tables=list(pool.map(lambda league:league_rows(league,season),CUP_LEAGUES.get(slug,[])))
  learned=fit_goal_model(history,str(today));score_fit=fit_score_rho(history,str(today))
  for e in events.values():
   try:
    day=datetime.datetime.fromisoformat(e['date'].replace('Z','+00:00')).astimezone(PARIS).date()
    if not today<=day<=end:continue
    cs=e['competitions'][0]['competitors']
    h=next(t for t in cs if t['homeAway']=='home');a=next(t for t in cs if t['homeAway']=='away')
    def team(t):
     x=t['team'];return dict(id=str(x['id']),name=x['displayName'],shortName=x.get('shortDisplayName'),crest=x.get('logo'))
    st=e['status']['type']['name'];status={'STATUS_SCHEDULED':'TIMED','STATUS_FINAL':'FINISHED','STATUS_FULL_TIME':'FINISHED','STATUS_POSTPONED':'POSTPONED'}.get(st,st)
    score=dict(home=int(h['score']),away=int(a['score'])) if status=='FINISHED' else dict(home=None,away=None)
    pred=rates(rows,str(h['team']['id']),str(a['team']['id']),form=form,elo=elo_ratings(history,str(today)),home_advantage=learn_home_advantage(history,str(today)),learned=learned,score_rho=score_fit['rho']) if status=='TIMED' else None
    if pred is None and status=='TIMED' and cup_tables:
     pred=cup_prediction(str(h['team']['id']),str(a['team']['id']),cup_tables,form)
     score_fit=dict(rho=-.08,sample=0,tested=0,accepted=False)
    result.append(dict(id='espn-'+e['id'],utcDate=e['date'],competition=dict(code=code,name=name,round_slug=(e.get('season') or {}).get('slug')),homeTeam=team(h),awayTeam=team(a),status=status,score=dict(fullTime=score),europe_pred=pred,europe_form={str(h['team']['id']):form.get(str(h['team']['id']),[]),str(a['team']['id']):form.get(str(a['team']['id']),[])},europe_score_fit=score_fit))
   except (ValueError,TypeError,KeyError,IndexError,StopIteration):continue
 return result
# Read-only evaluation of archived selections. No new scores or picks are fabricated.
archive_lock=threading.Lock()
archive_cache={}
archive_checked=False
espn_final_scores={}
ARCHIVE_BASE='https://raw.githubusercontent.com/abheekaree3-dev/Footpredict-Ai/footvision-telegram-state/telegram-state/'
ARCHIVE_MARKETS={'1','N','2','+1,5 buts','+2,5 buts','BTTS','1X','X2','12','-2,5 buts'}
def load_pick_archive(day):
 key=str(day)
 now=time.monotonic()
 with archive_lock: previous=archive_cache.get(key)
 if previous and now-previous[0]< (21600 if previous[1] in ('ok','absent') else 900):return
 status='unavailable'; picks=[]
 try:
  with urllib.request.urlopen(ARCHIVE_BASE+key+'-picks.json',timeout=5) as r:
   item=json.loads(r.read(256000))
  if item.get('date')!=key or not isinstance(item.get('picks'),list):raise ValueError('invalid archive')
  seen=set()
  for p in item['picks']:
   if not isinstance(p,dict) or not isinstance(p.get('market'),str) or not isinstance(p.get('name'),str) or p.get('id') is None:continue
   market=OUTCOME_CODES.get(p['market'].strip().casefold(),p['market'].strip())
   k=(str(p['id']),market)
   if k in seen:continue
   seen.add(k)
   picks.append(dict(date=key,id=str(p['id']),name=p['name'],market=market,probability=archived_probability(p)))
  status='ok'
 except urllib.error.HTTPError as e:
  if e.code==404:status='absent'
 except (OSError,ValueError,TypeError):pass
 with archive_lock:
  if status=='unavailable' and previous and previous[1]=='ok':return
  archive_cache[key]=(now,status,picks)

# Audit historical pre-kickoff snapshots independently of Telegram's selected subset.
snapshot_archive={}
snapshot_archive_status='loading'
snapshot_archive_next=0
SNAPSHOT_LIST='https://api.github.com/repos/abheekaree3-dev/Footpredict-Ai/contents/telegram-state?ref=footvision-telegram-state'
def parse_snapshot_archive(day,item):
 result=[]
 stamp=datetime.datetime.fromisoformat(item['generated_at_utc'].replace('Z','+00:00'))
 if stamp.tzinfo is None or stamp.astimezone(PARIS).date().isoformat()!=day:raise ValueError('snapshot not dated correctly')
 if item.get('errors') or item.get('model_coverage',{}).get('source_warnings'):raise ValueError('incomplete snapshot')
 seen=set()
 for m in item['matches']:
  try:
   if m['date']!=day or m['status'] not in ('TIMED','SCHEDULED'):continue
   kickoff=datetime.datetime.fromisoformat(m['kickoff_utc'].replace('Z','+00:00'))
   if kickoff.tzinfo is None or kickoff<=stamp:continue
   mid=str(m['match_id'])
   if mid in seen:continue
   seen.add(mid)
   markets=m.get('display_markets') or {}
   for category in ('1x2','goals','btts','score','scorer'):
    pick=markets.get(category)
    if not pick:continue
    choices=pick if isinstance(pick,list) else [pick]
    if not choices or not isinstance(choices[0],dict):continue
    selection=choices[0].get('selection');p=choices[0].get('probability')
    if not isinstance(selection,str) or type(p) not in (int,float) or not math.isfinite(p) or not 0<=p<=100:continue
    result.append(dict(id=mid,date=day,category=category,selection=selection,probability=p,top3=[x['selection'] for x in choices[:3] if isinstance(x,dict) and isinstance(x.get('selection'),str)] if category=='score' else []))
  except (KeyError,ValueError,TypeError):continue
 return result
def load_snapshot_audit(today):
 global snapshot_archive_status,snapshot_archive_next
 now=time.monotonic()
 if now<snapshot_archive_next:return
 snapshot_archive_next=now+1800
 try:
  discovery_ok=True
  try:
   request=urllib.request.Request(SNAPSHOT_LIST,headers={'Accept':'application/vnd.github+json','User-Agent':'Footvision-AI'})
   with urllib.request.urlopen(request,timeout=8) as r:files=json.loads(r.read(1500000))
   if not isinstance(files,list):raise ValueError('archive list')
  except (OSError,ValueError,TypeError) as e:
   discovery_ok=False
   print('Snapshot archive listing unavailable:',getattr(e,'code',type(e).__name__),flush=True)
   files=[{'name':name} for name in ["2026-12-15-snapshot-0720.json","2026-12-15-snapshot-0725.json","2026-12-16-snapshot-0745.json","2026-12-17-snapshot-0746.json","2026-12-18-snapshot-0745.json","2026-12-19-snapshot-0736.json","2026-12-20-snapshot-0738.json","2026-12-21-snapshot-0807.json"]]
  names={}
  for f in files:
   name=f.get('name','')
   if not isinstance(name,str) or len(name)!=29 or not name.endswith('.json') or name[10:20]!='-snapshot-':continue
   day=name[:10];part=name[20:24]
   if not part.isdigit() or not str(today-datetime.timedelta(days=30))<=day<str(today):continue
   names.setdefault(day,[]).append(name)
  for day,options in sorted(names.items(),reverse=True):
   with archive_lock:existing=snapshot_archive.get(day)
   if existing and existing[0]==min(options):continue
   for name in sorted(options):
    try:
     with urllib.request.urlopen(ARCHIVE_BASE+name,timeout=6) as r:item=json.loads(r.read(1500000))
     picks=parse_snapshot_archive(day,item)
     with archive_lock:snapshot_archive[day]=(name,picks)
     break
    except (OSError,ValueError,TypeError,KeyError):continue
  with archive_lock:
   snapshot_archive_status='available' if discovery_ok and all(day in snapshot_archive for day in names) else 'partial'
   for day in list(snapshot_archive):
    if day<str(today-datetime.timedelta(days=30)):del snapshot_archive[day]
 except (OSError,ValueError,TypeError):
  with archive_lock:snapshot_archive_status='unavailable'
def snapshot_market_report(today,archives,scores,status):
 result={}
 for window in (7,30):
  begin=str(today-datetime.timedelta(days=window));end=str(today)
  selected=[p for day,(_,picks) in archives.items() if begin<=day<end for p in picks]
  groups={}
  for category in ('1x2','goals','btts','score','scorer'):
   subset=[p for p in selected if p['category']==category];wins=losses=pending=unknown=top3=0;bs=[]
   for p in subset:
    score=scores.get((p['date'],p['id']))
    if category=='scorer':unknown+=1;continue
    if not score:pending+=1;continue
    if category=='score':
     actual=f'{score[0]}-{score[1]}';won=actual==p['selection'];top3+=int(actual in p['top3'])
    else:
     market='BTTS' if category=='btts' and p['selection']=='Oui' else p['selection']
     won=settle_pick(market,*score)
    if won is None:unknown+=1;continue
    wins+=int(won);losses+=int(not won);bs.append((p['probability']/100-int(won))**2)
   n=wins+losses
   groups[category]=dict(selections=len(subset),wins=wins,losses=losses,settled=n,pending=pending,unverified=unknown,success_rate=round(100*wins/n,1) if n else None,brier=round(sum(bs)/len(bs),4) if bs else None,top3_success=round(100*top3/n,1) if category=='score' and n else None)
  result[str(window)]=dict(archive_days=sum(begin<=day<end for day in archives),categories=groups)
 return dict(status=status,windows=result,notes='Première archive valide de chaque journée, uniquement pré-match. Les données manquantes et buteurs sans événements individuels ne sont pas évalués. Aucun résultat reconstruit.')
def refresh_archives():
 global archive_checked
 from concurrent.futures import ThreadPoolExecutor
 while True:
  try:
   today=datetime.datetime.now(PARIS).date()
   days=[today-datetime.timedelta(days=n) for n in range(1,31)]
   with ThreadPoolExecutor(max_workers=4) as pool:list(pool.map(load_pick_archive,days))
   load_snapshot_audit(today)
   with archive_lock:
    archive_checked=True
    for key in list(archive_cache):
     if key<str(days[-1]):del archive_cache[key]
    for key in list(espn_final_scores):
     if key[0]<str(days[-1]):del espn_final_scores[key]
  except Exception as e:print('Archive refresh failed:',type(e).__name__,flush=True)
  time.sleep(900)

def confirmed_score_index():
 scores={}
 with history_lock:
  rows=[m for batch in history_windows.values() for m in batch]
 for m in rows:
  try:
   score=m['score']
   if m['status']!='FINISHED' or score.get('duration') not in (None,'REGULAR'):continue
   h,a=score['fullTime']['home'],score['fullTime']['away']
   if type(h) is not int or type(a) is not int or min(h,a)<0:continue
   day=datetime.datetime.fromisoformat(m['utcDate'].replace('Z','+00:00')).astimezone(PARIS).date()
   scores[(str(day),str(m['id']))]=(h,a)
  except (KeyError,ValueError,TypeError):continue
 with archive_lock:scores.update(espn_final_scores)
 return scores

def archive_report(today,archives,scores,checked=True):
 entries=[]
 for day,(stamp,state,picks) in sorted(archives.items(),reverse=True):
  if not str(today-datetime.timedelta(days=30))<=day<str(today) or state!='ok':continue
  for p in picks:
   score=scores.get((day,p['id']))
   market=p['market']
   supported=market in ARCHIVE_MARKETS
   won=settle_pick(market,*score) if score and supported else None
   state='won' if won is True else 'lost' if won is False else 'pending' if supported else 'unverified_market'
   entries.append(dict(p,status=state,final_score=list(score) if score else None))
 def summary(window):
  start=str(today-datetime.timedelta(days=window)); batch=[p for p in entries if p['date']>=start]
  daystates=[archives.get(str(today-datetime.timedelta(days=n)),(0,'unchecked',[]))[1] for n in range(1,window+1)]
  wins=sum(p['status']=='won' for p in batch); losses=sum(p['status']=='lost' for p in batch)
  pending=sum(p['status']=='pending' for p in batch); unknown=sum(p['status']=='unverified_market' for p in batch)
  settled=wins+losses
  probabilities=[(p['probability']/100,p['status']=='won') for p in batch if p['status'] in ('won','lost') and p['probability'] is not None]
  return dict(window=window,archive_days=daystates.count('ok'),days_without_archive=daystates.count('absent'),days_unavailable=daystates.count('unavailable')+daystates.count('unchecked'),selections=len(batch),settled=settled,wins=wins,losses=losses,pending=pending,unverified_market=unknown,success_rate=round(100*wins/settled,1) if settled else None,brier=round(sum((p-w)**2 for p,w in probabilities)/len(probabilities),4) if probabilities else None,brier_sample=len(probabilities))
 return dict(ready=checked,as_of=str(today),source='Archives Telegram et scores confirmés des sources football',windows={'7':summary(7),'30':summary(30)},entries=entries,notes='Les dates du jour et futures ne sont pas incluses. Buteurs sans événements individuels non évalués. Résultats manquants exclus du taux.')

def historical_report():
 with archive_lock: archives=dict(archive_cache);checked=archive_checked;audits=dict(snapshot_archive);audit_status=snapshot_archive_status
 today=datetime.datetime.now(PARIS).date();scores=confirmed_score_index()
 result=archive_report(today,archives,scores,checked)
 result['market_audit']=snapshot_market_report(today,audits,scores,audit_status)
 return result

def publication_mode(now):
 if now.hour in (8,9):return 'morning'
 if now.hour==23 and now.minute>=30:return 'recap'
 return None

def telegram_groups(records,today,now):
 pools={'1X2':[],'GOALS':[],'BUTEURS':[]}
 for m in records:
  if m['date']!=today or m['status'] not in ('TIMED','SCHEDULED') or m['hour']<=now:continue
  for category,pick in (m.get('telegram_picks') or {}).items():
   if category not in pools:continue
   p,market=pick
   pools[category].append((p,m['match'],market,m['league'],m['hour']))
 groups={k:[] for k in pools};used=set()
 # Prefer an eligible match in each market, then fill a second round without repeats.
 for _ in range(2):
  for category in sorted(pools,key=lambda k:sum(x[1] not in used for x in pools[k])):
   items=[x for x in pools[category] if x[1] not in used]
   if not items:continue
   chosen=max(items);groups[category].append(chosen);used.add(chosen[1])
 return groups

class Handler(BaseHTTPRequestHandler):
 def do_HEAD(self):
  self.send_response(200);self.end_headers()
 def reply_json(self, payload):
  self.send_response(200);self.send_header('Content-Type','application/json');self.end_headers();self.wfile.write(json.dumps(payload).encode())
 def do_POST(self):
  secret=os.getenv('TELEGRAM_BOT_TOKEN','').strip()
  if self.path!='/api/telegram/publish' or not secret or not hmac.compare_digest(self.headers.get('Authorization',''),'Bearer '+secret):
   self.send_error(403);return
  now=datetime.datetime.now(PARIS)
  today=now.date().isoformat()
  mode=self.headers.get('X-Footvision-Mode')
  if self.headers.get('X-Footvision-Date')!=today or not (mode=='manual' or (mode in ('morning','recap') and mode==publication_mode(now))):
   self.send_error(409,'Outside Paris publication window');return
  key=(today,mode)
  if not publish_lock.acquire(blocking=False):
   self.send_error(409);return
  try:
   port=int(os.getenv('PORT','10000'))
   with urllib.request.urlopen(f'http://127.0.0.1:{port}/api/predictions',timeout=120) as response:data=json.load(response)
   if key in published_days:
    self.send_error(409,'Publication already attempted');return
   if data.get('errors'):raise ValueError('source unavailable')
   if data.get('model_coverage',{}).get('source_warnings'):raise ValueError('fixture sources incomplete')
   def send_text(message):
    payload=json.dumps({'chat_id':os.environ['TELEGRAM_CHAT_ID'].strip(),'text':message,'parse_mode':'HTML','disable_web_page_preview':True}).encode()
    request=urllib.request.Request('https://api.telegram.org/bot'+secret+'/sendMessage',data=payload,headers={'Content-Type':'application/json'})
    with urllib.request.urlopen(request,timeout=25) as rr:reply=json.load(rr)
    if not reply.get('ok') or type(reply.get('result',{}).get('message_id')) is not int:raise ValueError('message rejected or not confirmed')
    return reply['result']['message_id']
   if mode=='recap':
    size=int(self.headers.get('Content-Length','0'))
    if not 0<size<=16000:raise ValueError('invalid recap input')
    receipt=json.loads(self.rfile.read(size))
    if receipt.get('date')!=today or not isinstance(receipt.get('picks'),list) or not 1<=len(receipt['picks'])<=10:raise ValueError('no archived picks')
    results={str(m['match_id']):m for m in data['matches'] if m.get('date')==today}
    lines=[];wins=0;settled=0;calibration_samples={}
    for p in receipt['picks']:
     m=results.get(str(p['id']),{});score=m.get('final_score') or {}
     home,away=score.get('home'),score.get('away')
     final=m.get('status')=='FINISHED' and type(home) is int and type(away) is int
     won=settle_pick(p['market'],home,away) if final else None
     if won is not None:
      settled+=1;wins+=int(won)
      probability=archived_probability(p)
      if probability is not None:
       market=OUTCOME_CODES.get(str(p['market']).strip().casefold(),p['market'])
       calibration_samples.setdefault(str(market),[]).append((probability,won))
     market_code=OUTCOME_CODES.get(str(p['market']).strip().casefold(),p['market'])
     label='✅ Réussi' if won is True else '❌ Raté' if won is False else '⚪ Non évaluable' if market_code not in ARCHIVE_MARKETS else '⏳ Résultat non confirmé'
     ft=f' · {home}–{away}' if final else ''
     lines.append(f"{label} | {escape(str(p['name'])[:180])}{ft} · {escape(str(OUTCOME_LABELS.get(p['market'],p['market']))[:80])}")
    tally=f"{wins}/{settled} réussis · {len(lines)-settled} non évalués" if settled else f"Aucun résultat confirmé · {len(lines)} non évalués"
    published_days.add(key)
    msgid=send_text('🌙 <b>FOOTVISION AI | BILAN DU JOUR</b>\n'+now.strftime('%d/%m/%Y')+'\n\n'+tally+'\n\n'+'\n'.join(lines))
    print('Telegram recap published:',today,'message_id',msgid,flush=True)
    self.reply_json({'date':today,'mode':mode,'message_id':msgid,'calibration':{k:calibration_report(v) for k,v in calibration_samples.items()}});return
   groups=telegram_groups(data['matches'],today,now.strftime('%H:%M'))
   from html import unescape
   if not any(groups.values()):
    self.send_error(422,'No eligible upcoming selections');return
   top=[x for items in groups.values() for x in items]
   def fmt(item):
    p,name,market,league,hour=item
    market=OUTCOME_LABELS.get(market,market)
    return f'⚽ <b>{escape(unescape(name))}</b>\n{escape(league)} · {escape(hour)} 🇫🇷\n🎯 {escape(market)}  |  <b>{p} %</b>'
   lines=[]
   for category,items in groups.items():
    lines.append('<b>'+category+'</b>')
    lines.extend(fmt(x) for x in items)
    if not items:lines.append('Aucune estimation disponible.')
   lines.append('Buteurs : estimation si participation, titularisation non confirmée.')
   greetings=['Yo la team ! Ça dit quoi ? 🔥','Salut la famille ! On se retrouve pour une nouvelle journée de foot ⚽','Hello la team ! Au programme aujourd’hui : du foot et des stats 💙','Bien ou quoi la team ? 👊','Yo les passionnés ! Prêts pour les matchs du jour ?','Salut tout le monde ! On fait le point sur les affiches du jour 👀','Bon réveil la famille FOOTVISION ! ☀️']
   greeting=greetings[datetime.date.fromisoformat(today).toordinal()%len(greetings)]

   intro=('🧪 <b>TEST DE VALIDATION</b>\n' if mode=='manual' else '')+'🏆 <b>FOOTVISION AI | LES PICKS DU JOUR</b>\n'+datetime.date.fromisoformat(today).strftime('%d/%m/%Y')+'\n━━━━━━━━━━━━━━\n\n'
   footer='\n\n━━━━━━━━━━━━━━\n🔗 <a href="https://footvision-ai-s79k.onrender.com">Toutes les analyses</a>\n<i>Estimations non calibrées. Aucun gain garanti.</i>'
   public_picks=[]
   for p,name,market,league,hour in top[:10]:
    match=next(x for x in data['matches'] if x['match']==name and x['date']==today)
    public_picks.append(dict(id=match['match_id'],name=unescape(name),market=market,prob=p,hour=hour))
   published_days.add(key)
   message_id=send_text('<b>'+greeting+'</b>\n\n'+intro+'\n\n'.join(lines)+footer)
   receipt=dict(date=today, mode=mode, picks=public_picks, message_id=message_id, combo_status='not_applicable')
   print('Telegram text published:',today,'message_id',message_id,flush=True)
   combo=[]
   while len(combo)>=2 and math.prod(x[0]/100 for x in combo)<.8:combo=combo[:-1]
   if len(combo)<2:
    self.reply_json(receipt);return
   try:
    estimate=math.prod(x[0]/100 for x in combo)*100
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
      photo_reply=json.load(rr)
      if not photo_reply.get('ok') or type(photo_reply.get('result',{}).get('message_id')) is not int:raise ValueError('combo photo not confirmed')
      receipt['combo_status']='sent';receipt['combo_message_id']=photo_reply['result']['message_id']
      print('Telegram combo published:',today,'message_id',receipt['combo_message_id'],flush=True)
   except Exception as e:
    receipt['combo_status']='unconfirmed'
    print('Telegram combo unconfirmed:',type(e).__name__,flush=True)
   self.reply_json(receipt)
  except Exception as e:
   print('Telegram publish failed:',type(e).__name__,flush=True);self.send_error(502)
  finally:publish_lock.release()
 def do_GET(self):
  if self.path.split('?')[0]=='/api/history':
   self.reply_json(historical_report());return
  if self.path.split('?')[0]=='/api/status':
   with snapshot_lock: current=snapshot
   now=datetime.datetime.now(datetime.timezone.utc)
   ready=bool(current and current[5]==now.astimezone(PARIS).date() and (now-current[4]).total_seconds()<=1800)
   self.reply_json(dict(version='V10',ready=ready,generated_at_utc=current[4].isoformat() if current else None,matches=len(current[2]) if current else 0,revision=os.getenv('RENDER_GIT_COMMIT',''),refresh_interval_seconds=300));return
  if self.path=='/api/performance':
   self.reply_json(dict(validation=list(model_reports.copy().values()),reference='Moyenne des buts de la ligue',prospective='Comparaison ancien moteur / ML non encore disponible'));return
  if self.path=='/health':
   self.send_response(200);self.end_headers();self.wfile.write(b'ok; telegram=workflow-only');return
  if self.path.split('?')[0] in ('/favicon.ico','/apple-touch-icon.png','/apple-touch-icon-precomposed.png'):
   self.send_response(204);self.end_headers();return
  with snapshot_lock: current=snapshot
  if current is None or current[5]!=datetime.datetime.now(ZoneInfo('Europe/Paris')).date():
   path=self.path.split('?')[0]
   self.send_response(503);self.send_header('Retry-After','30');self.send_header('Cache-Control','no-store');self.send_header('Content-Type','application/json' if path in ('/api/predictions','/api/telegram/preview') else 'text/plain; charset=utf-8' if path=='/pronostics.txt' else 'text/html; charset=utf-8');self.end_headers()
   message='Actualisation des statistiques en cours. Réessayez dans quelques secondes.'
   body=json.dumps(dict(matches=[],errors=['Actualisation en cours'],ready=False)) if path in ('/api/predictions','/api/telegram/preview') else message if path=='/pronostics.txt' else '<!doctype html><html lang="fr"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta http-equiv="refresh" content="15"><title>FOOTVISION AI</title><body style="background:#091526;color:#e9f2ff;font:16px system-ui;padding:24px"><h1>FOOTVISION AI</h1><p>'+message+'</p><p>Chargement automatique…</p></body></html>'
   self.wfile.write(body.encode());return
  cards,errors,records,coverage,captured,today,end=current
  if (datetime.datetime.now(datetime.timezone.utc)-captured).total_seconds()>1800:
   errors=['Statistiques anciennes : actualisation en cours']
  if self.path.split('?')[0]=='/api/telegram/preview':
   now=datetime.datetime.now(PARIS)
   warnings=coverage.get('source_warnings',[])
   groups=telegram_groups(records,str(today),now.strftime('%H:%M')) if not errors and not warnings else {}
   self.reply_json(dict(date=str(today),groups=groups,ready=not bool(errors or warnings),published=False,errors=errors,source_warnings=warnings,mode=publication_mode(now),eligible_count=sum(len(items) for items in groups.values()),generated_at_utc=captured.isoformat()));return
  if self.path.split('?')[0]=='/pronostics.txt':
   lines=['FOOTVISION AI — '+str(today)+' — estimations non calibrées']
   for m in records:
    if m['date']!=str(today) or m['status'] not in ('TIMED','SCHEDULED') or m['hour']<=datetime.datetime.now(PARIS).strftime('%H:%M'):continue
    for category,pick in (m.get('display_markets') or {}).items():
     for option in (pick if isinstance(pick,list) else [pick]):
      market=option['selection'];p=option['probability']
      qualifier=' (si participation)' if option.get('conditional_on_playing') else ''
      lines.append(f"{m['hour']} | {unescape(m['match'])} | {category} | {market}{qualifier} | {p}%")
   if errors or coverage.get('source_warnings'):lines.append('Données partielles : source indisponible')
   if len(lines)==1:lines.append('Aucune sélection disponible')
   self.send_response(200);self.send_header('Content-Type','text/plain; charset=utf-8');self.end_headers();self.wfile.write(('\n'.join(lines)).encode());return
  if self.path.split('?')[0]=='/api/predictions':
   self.send_response(503 if errors else 200);self.send_header('Content-Type','application/json');self.end_headers();self.wfile.write(json.dumps(dict(matches=records,errors=errors,ready=not bool(errors),generated_at_utc=captured.isoformat(),revision=os.getenv('RENDER_GIT_COMMIT',''),model_coverage=coverage)).encode());return
  page='''<!doctype html><html lang="fr"><meta http-equiv="refresh" content="900"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>FOOTVISION AI</title><style>body{background:#091526;color:#e9f2ff;font:16px system-ui;margin:0 auto;max-width:900px;padding:20px}h1{color:#56e6a0}article{background:#14263c;border:1px solid #28435c;border-radius:16px;padding:16px;margin:12px 0}h2{font-size:19px}section{display:flex;flex-wrap:wrap;gap:8px}span{background:#203950;padding:10px;border-radius:9px;font-size:12px}b{display:block;color:#56e6a0;font-size:19px}select{background:#203950;color:white;border:1px solid #456;padding:10px;border-radius:8px}h2 img{vertical-align:middle;margin-right:5px;object-fit:contain}small,p{color:#b4c7db}button{background:#56e6a0;color:#092219;border:0;padding:12px;border-radius:10px;font-weight:bold}body{background:radial-gradient(ellipse at 15% 0%,#17634d 0%,transparent 35%),radial-gradient(ellipse at 90% 10%,#164e43 0%,transparent 35%),repeating-linear-gradient(105deg,transparent 0 90px,#ffffff05 91px 92px),#050e12;background-attachment:fixed}article{background:linear-gradient(145deg,#132d29,#09171e);border:1px solid #28644f;box-shadow:0 8px 24px #0005}h2 img{width:48px;height:48px;background:#ffffffed;border-radius:12px;padding:5px}h1{font-size:clamp(28px,6vw,48px);letter-spacing:2px;text-shadow:0 0 25px #36ff9970}span{background:#102e28;border:1px solid #23513f} .hero{position:relative;overflow:hidden;padding:32px 20px;border:1px solid #398a69;border-radius:24px;background:radial-gradient(ellipse at 50% 110%,#298452,transparent 65%),linear-gradient(160deg,#102d28,#061013);margin-bottom:20px}.hero:after{content:"";position:absolute;inset:0;pointer-events:none;background:repeating-linear-gradient(120deg,transparent 0 45px,#b6ffdd08 46px 48px)}.hero small{color:#8df9c1}.hero h1{margin:8px 0}.hero p{letter-spacing:3px;font-size:12px} .matchup{display:grid;grid-template-columns:minmax(0,1fr) 40px minmax(0,1fr);align-items:center;text-align:center;gap:8px;margin:20px 0}.club{display:flex;flex-direction:column;align-items:center;gap:10px;overflow-wrap:anywhere}.club img{width:64px;height:64px;object-fit:contain;background:#fff;border-radius:14px;padding:8px}.club strong{font-size:15px}.versus{color:#8df9c1;font-weight:900;font-size:18px}article{border-color:#388a65;background:linear-gradient(145deg,#173b30,#081b18)}section span{flex:1 0 18%;text-align:center}section span b{font-size:21px}body{background:#091426 url('https://raw.githubusercontent.com/abheekaree3-dev/footstats-ai/main/background.png') center top/100% auto fixed no-repeat;color:#eee}body:before{content:'';position:fixed;inset:0;z-index:-1;background:#07122277}.hero{background:#071222b0;border:1px solid #b58b45;border-radius:16px;padding:20px}.hero:after{display:none}.hero h1,.hero small,h1,b,.versus{color:#e5bf69;text-shadow:none}.hero p{letter-spacing:1px}article{background:rgba(12,25,45,.94);border:1px solid #30415a;border-left:3px solid #c9a45b;border-radius:14px}.club img{width:48px;height:48px;background:transparent;padding:0;border-radius:0}.club strong{font-size:13px}.matchup{margin:14px 0}section{display:block}section span{display:flex;align-items:center;justify-content:space-between;background:transparent;border:0;border-top:1px solid #ffffff20;border-radius:0;padding:10px 0;font-size:13px}section span b{font-size:25px;color:#e5bf69}button,select{background:#182941;color:#e5bf69;border:1px solid #685b3d;font-size:13px}small,p{color:#c6d3e2}section small{font-size:10px;letter-spacing:1.5px;color:#c9a45b}section span{padding:7px 0;border:0}.matchup{margin:10px 0}.club img{width:42px;height:42px}article{padding:13px}#categories{display:grid;grid-template-columns:1fr 1fr;gap:8px;margin:12px 0}#categories button.active{background:#e5bf69;color:#0d192c}article[hidden]{display:none}</style><style>body{padding:12px}.hero{padding:12px;margin-bottom:10px}.hero h1{font-size:26px}#categories{display:flex;overflow-x:auto;gap:6px}#categories button{white-space:nowrap;flex-shrink:0}#dates{display:flex;overflow-x:auto;gap:6px;margin:12px 0}#dates button.active{background:#e5bf69;color:#091426}#search{background:#182941;color:white;border:1px solid #685b3d;border-radius:8px;padding:10px;box-sizing:border-box;width:100%}.league-heading{background:#26364b;color:#e5bf69;padding:10px;margin:12px 0 0;font-size:14px}.league-heading[hidden]{display:none}article{display:grid;grid-template-columns:minmax(0,1fr) minmax(85px,30%);gap:4px 12px;border-radius:0;margin:0;padding:10px;border-left:0;box-shadow:none}article>small{grid-column:1/-1;font-size:10px}.matchup{display:flex;flex-direction:column;align-items:stretch;margin:0;gap:8px;text-align:left}.club{flex-direction:row;gap:8px}.club img{width:26px;height:26px}.versus{display:none}article section{align-self:center;text-align:right}section span{display:block;padding:3px 0;text-align:right}section span b{font-size:22px}section small{letter-spacing:0;font-size:9px}.fav{padding:4px 8px;justify-self:start}article[hidden]{display:none}</style><style>body{padding:8px;background-image:linear-gradient(#071222b8,#071222df),url(https://raw.githubusercontent.com/abheekaree3-dev/footstats-ai/main/background.png)}.compact-head{display:flex;align-items:center;justify-content:space-between;gap:8px;padding:4px 2px}.compact-head h1{font-size:21px;margin:0;letter-spacing:1px}.compact-head small{font-size:11px}.compact-head button{padding:5px 12px;font-size:20px}#dates,#categories{margin:6px 0;scrollbar-width:none}#dates button,#categories button{padding:8px;font-size:11px;flex-shrink:0}#search{padding:7px;font-size:12px}#day{display:none}#league,#sort{padding:6px;font-size:11px}#category-note,.risk{font-size:10px;margin:5px 0}.league-heading{margin:5px 0 0;padding:7px}article{padding:7px}.club img{width:22px;height:22px}</style><header class="compact-head"><h1>FOOTVISION AI <small>V10</small></h1><button onclick="location.reload()" aria-label="Actualiser">↻</button></header><div id="account" style="background:#182941;padding:10px;border-radius:10px;margin:8px 0"><details id="account-form"><summary>Connexion / Créer un compte</summary><form id="auth-form"><input id="auth-email" type="email" autocomplete="email" placeholder="Adresse e-mail" required style="width:95%;padding:10px;margin:6px 0"><input id="auth-password" type="password" autocomplete="current-password" placeholder="Mot de passe" minlength="8" style="width:95%;padding:10px;margin:6px 0"><button type="submit">Se connecter</button> <button type="button" id="signup">Créer un compte</button> <button type="button" id="recover">Mot de passe oublié</button></form></details><div id="account-user" hidden><span id="account-email"></span> <button id="logout">Déconnexion</button></div><p id="auth-status" role="status"></p></div><script type="module">
import {createClient} from 'https://cdn.jsdelivr.net/npm/@supabase/supabase-js@2/+esm';
const client=createClient('https://dqgcjudxysufxncayjtq.supabase.co','sb_publishable_bF0kuSwJs1OSepn5762a-Q_vepP82zg');
const el=id=>document.getElementById(id), email=()=>el('auth-email').value.trim(), password=()=>el('auth-password').value;
const msg=t=>el('auth-status').textContent=t;
let recovery=false;
function show(session){el('account-form').hidden=!!session;el('account-user').hidden=!session;el('account-email').textContent=session?'Compte gratuit · '+session.user.email:'';}
client.auth.onAuthStateChange((event,session)=>{show(session);if(event==='PASSWORD_RECOVERY'){recovery=true;el('account-form').hidden=false;el('account-form').open=true;el('auth-email').required=false;msg('Saisis ton nouveau mot de passe puis appuie sur Se connecter.');}});
async function run(fn,success){try{const {error}=await fn();msg(error?'Erreur Supabase : '+(error.code||error.status||'auth')+' — '+error.message:success);}catch(e){msg('Connexion indisponible. Réessaie plus tard.');}}
el('auth-form').onsubmit=e=>{e.preventDefault();if(password().length<8){msg('8 caractères minimum.');return;}if(recovery){run(async()=>{const r=await client.auth.updateUser({password:password()});if(!r.error){recovery=false;el('auth-email').required=true;el('account-form').hidden=true;}return r;},'Mot de passe modifié.');}else run(()=>client.auth.signInWithPassword({email:email(),password:password()}),'Connexion réussie.');};
el('signup').onclick=()=>{if(!el('auth-email').reportValidity()||password().length<8){msg('E-mail valide et 8 caractères minimum.');return;}run(()=>client.auth.signUp({email:email(),password:password()}),'Inscription demandée. Vérifie tes e-mails.');};
el('recover').onclick=()=>{if(el('auth-email').reportValidity())run(()=>client.auth.resetPasswordForEmail(email()),'Si le compte existe, un e-mail de récupération sera envoyé.');};
el('logout').onclick=()=>run(()=>client.auth.signOut(),'Déconnexion réussie.');
</script><details style="padding:8px;background:#182941;border-radius:8px"><summary>Performance IA</summary><div id="ml-report">Chargement…</div><hr><h3>Historique des sélections Telegram</h3><div id="archive-report">Chargement…</div><details><summary>Voir les sélections et résultats</summary><div id="archive-entries"></div></details></details><script>fetch('/api/history').then(r=>r.json()).then(d=>{const el=document.getElementById('archive-report'),entries=document.getElementById('archive-entries');el.textContent='';if(!d.ready){el.textContent='Archives en cours de chargement.';return}for(const w of Object.values(d.windows)){const p=document.createElement('p');p.textContent=w.window+' jours : '+(w.success_rate===null?'Aucun résultat évalué':w.success_rate+' % · '+w.wins+'/'+w.settled+' réussis')+' · '+w.archive_days+' jours archivés · '+w.pending+' en attente · '+w.unverified_market+' non évaluables';el.appendChild(p)}const note=document.createElement('small');note.textContent=d.notes;el.appendChild(note);if(d.market_audit){const h=document.createElement('h3');h.textContent='Précision par catégorie · archives du site';el.appendChild(h);if(d.market_audit.status!=='available'){const warning=document.createElement('small');warning.textContent='Couverture partielle des archives : certaines journées peuvent manquer.';el.appendChild(warning)}const labels={'1x2':'1X2',goals:'Buts',btts:'BTTS',score:'Score exact',scorer:'Buteurs'};for(const [window,w] of Object.entries(d.market_audit.windows)){const p=document.createElement('p');p.textContent=window+' jours · '+w.archive_days+' jours archivés';el.appendChild(p);for(const [k,v] of Object.entries(w.categories)){const line=document.createElement('p');line.textContent=labels[k]+' : '+(v.success_rate===null?'Non évalué':v.success_rate+' % · '+v.wins+'/'+v.settled)+(k==='score'&&v.top3_success!==null?' · top 3 : '+v.top3_success+' %':'')+' · '+v.pending+' en attente · '+v.unverified+' non évaluables';el.appendChild(line)}}const n=document.createElement('small');n.textContent=d.market_audit.notes;el.appendChild(n)}for(const x of d.entries){const p=document.createElement('p');p.textContent=x.date+' · '+x.name+' · '+x.market+' · '+(x.probability===null?'':x.probability+' % · ')+(x.final_score?x.final_score.join('-')+' · ':'')+({won:'Gagné',lost:'Perdu',pending:'Résultat non confirmé',unverified_market:'Non évaluable'}[x.status]);entries.appendChild(p)}}).catch(()=>document.getElementById('archive-report').textContent='Archives indisponibles');</script><script>fetch('/api/performance').then(r=>r.json()).then(d=>{const el=document.getElementById('ml-report');const v=d.validation;el.textContent=v.length?v.map(x=>x.total+' matchs · '+x.tested+' testés · '+(x.tested?(x.accepted?'ML retenu':'ML non retenu')+' · perte ML '+x.ml_loss+' / référence '+x.reference_loss:'Données insuffisantes')).join(' | '):'Pas encore de données de validation';el.appendChild(document.createElement('hr'));el.append(d.prospective)}).catch(()=>document.getElementById('ml-report').textContent='Données indisponibles');</script><div id="dates"></div><input id="search" placeholder="Rechercher une équipe ou un championnat"><nav id="categories"><button data-tab="fixtures">MATCHS</button><button data-tab="top">TOP PRONOS</button><button data-tab="1x2">1X2</button><button data-tab="goals">OVER / UNDER</button><button data-tab="btts">BTTS</button><button data-tab="score">SCORE EXACT</button><button data-tab="scorer">BUTEURS PROBABLES</button></nav><div style="margin-top:12px;display:flex;flex-wrap:wrap;gap:8px"><select id="day"><option value="">Toutes les dates</option></select><select id="league"><option value="">Tous les championnats</option></select><button id="sort">Trier par probabilité</button></div><p><label><input id="fr-eligible" type="checkbox"> Compétitions vérifiées ANJ (France)</label></p><p id="fr-note" hidden>Filtre limité aux compétitions et tours vérifiés. Disponibilité du pari chez un opérateur non vérifiée. <a href="https://ressources.anj.fr/sport/competitions_sportives_support_paris_autorises.pdf#page=16" target="_blank" rel="noopener noreferrer">Liste ANJ</a>.</p><p id="category-note"></p><p><small>Football data provided by the Football-Data.org API</small></p><p class="risk">Probabilités estimées · modèle non calibré.</p>'''+''.join('<p>'+escape(e)+'</p>' for e in errors+coverage.get('source_warnings',[]))+(''.join(cards) or '<p>Aucun match disponible.</p>')+'''<script>const cards=[...document.querySelectorAll('article')],day=document.querySelector('#day'),league=document.querySelector('#league'),tabs=[...document.querySelectorAll('[data-tab]')],note=document.querySelector('#category-note');let category='fixtures';for(const [el,key] of [[day,'date'],[league,'league']])for(const v of [...new Set(cards.map(a=>a.dataset[key]))].sort())el.add(new Option(v,v));day.value=cards.length?cards[0].dataset.date:"";const search=document.querySelector('#search'),dates=document.querySelector('#dates'),fr=document.querySelector('#fr-eligible'),frNote=document.querySelector('#fr-note');const now=new Date();for(let i=0;i<7;i++){const d=new Date(now);d.setDate(d.getDate()+i);const v=new Intl.DateTimeFormat("sv-SE",{timeZone:"Europe/Paris",year:"numeric",month:"2-digit",day:"2-digit"}).format(d);if(![...day.options].some(o=>o.value===v))day.add(new Option(v,v));if(i===0)day.value=v}const opts=[...day.options].sort((a,b)=>a.value.localeCompare(b.value));for(const opt of opts){const b=document.createElement('button');b.textContent=opt.value?opt.value.slice(8)+'/'+opt.value.slice(5,7):'Toutes';b.dataset.day=opt.value;b.onclick=()=>{day.value=opt.value;filter()};dates.append(b)}function filter(){let count=0;frNote.hidden=!fr.checked;cards.forEach(a=>{a.hidden=(fr.checked&&a.dataset.fr!=='1')||(category==='top'?(!['1x2','goals','btts'].includes(a.dataset.category)||Number(a.dataset.max)<80):a.dataset.category!==category||(category==='goals'&&a.textContent.includes('BTTS')))||!a.textContent.toLowerCase().includes(search.value.toLowerCase())||(day.value&&a.dataset.date!==day.value)||(league.value&&a.dataset.league!==league.value);if(!a.hidden)count++});if(category==='top'){const best=new Map();for(const a of cards.filter(a=>!a.hidden)){const k=a.dataset.date+'|'+a.dataset.league+'|'+a.querySelector('.matchup').textContent;const old=best.get(k);if(!old||Number(a.dataset.max)>Number(old.dataset.max)){if(old)old.hidden=true;best.set(k,a)}else a.hidden=true}count=best.size}document.querySelectorAll('.league-heading').forEach(h=>h.remove());let last='';for(const a of document.querySelectorAll('article:not([hidden])')){if(a.dataset.league!==last){const h=document.createElement('h2');h.className='league-heading';h.textContent=a.dataset.league;a.before(h);last=a.dataset.league}}dates.querySelectorAll('button').forEach(b=>b.classList.toggle('active',b.dataset.day===day.value));tabs.forEach(t=>t.classList.toggle('active',t.dataset.tab===category));note.textContent=category==='fixtures'?(count?count+' match(s) programmés':'Aucun match fourni par les sources pour cette date.'):category==='scorer'?(count?count+' sélection(s) · estimations conditionnelles à la participation':'Aucun buteur disponible : statistiques individuelles absentes.'):category==='btts'?count+' match(s) · BTTS Oui, sans seuil':category==='score'?'Trois scores les plus probables · estimations non calibrées.':category==='1x2'?(count?count+' match(s) · issue la plus probable, sans seuil':'Aucune estimation disponible.'):category==='goals'?(count?count+' match(s) · sans seuil':'Aucune estimation de buts disponible.'):count?count+' sélection(s) · seuil 80 %':cards.some(a=>(!day.value||a.dataset.date===day.value)&&(!league.value||a.dataset.league===league.value))?'Matchs disponibles dans les autres rubriques, aucun top pronostic à 80 %.':'Aucun match analysé pour cette date et ces filtres.';if(fr.checked&&!count)note.textContent='Aucun résultat dans le périmètre ANJ vérifié pour ces filtres.'}tabs.forEach(t=>t.onclick=()=>{category=t.dataset.tab;filter()});day.onchange=league.onchange=search.oninput=fr.onchange=filter;cards.sort((a,b)=>a.dataset.league.localeCompare(b.dataset.league)).forEach(a=>document.body.appendChild(a));filter();document.querySelector('#sort').onclick=()=>{cards.sort((a,b)=>a.dataset.league.localeCompare(b.dataset.league)||Number(b.dataset.max)-Number(a.dataset.max)).forEach(a=>document.body.appendChild(a));filter()};</script></html>'''
  self.send_response(200 if not errors else 503);self.send_header('Content-Type','text/html; charset=utf-8');self.end_headers();self.wfile.write(page.encode())
snapshot_lock=threading.Lock()
snapshot=None

def refresh_snapshot():
 global snapshot
 while True:
  try:
    cards=[];errors=[];records=[];coverage={}
    captured=datetime.datetime.now(datetime.timezone.utc)
    today=datetime.datetime.now(ZoneInfo('Europe/Paris')).date();end=today+datetime.timedelta(days=7)
    try:
     matches=[];source_warnings=[];primary_ok=False;extra_ok=False
     try:
      matches=api(f'matches?dateFrom={today}&dateTo={end}')['matches'];primary_ok=True
     except Exception as e:source_warnings.append('Football-Data indisponible : '+str(getattr(e,'code',type(e).__name__)))
     try:
      extra=european_matches(today,end);extra_ok=True
     except Exception as e:
      extra=[];source_warnings.append('ESPN indisponible : '+str(getattr(e,'code',type(e).__name__)))
     if not primary_ok and not extra:raise RuntimeError('No verified fixture source')
     if not extra_ok and not matches:raise RuntimeError('No verified fixture source')
     if extra:
      codes={m['competition']['code'] for m in extra}
      matches=[m for m in matches if m['competition']['code'] not in codes]+extra
     tables={};scorers={}
     domestic_history,coverage=history_features(today)
     coverage.update(domestic_predictions=0,with_recent_form=0,with_elo=0,with_form_both=0,standings_unavailable=[],scorers_unavailable=[],source_warnings=source_warnings,history_target_days=56,lineups_verified=False)
     for m in sorted(matches,key=lambda x:x['utcDate']):
      c=m['competition'];h=m['homeTeam'];a=m['awayTeam'];cid=c['code'];pred=m.get('europe_pred');form=m.get('europe_form',{});table={};score_fit=m.get('europe_score_fit') or dict(rho=-.08,sample=0,tested=0,accepted=False)
      if m['status'] in ('TIMED','SCHEDULED') and cid in DOMESTIC_CODES:
       if cid not in tables:
        try:tables[cid]={s['type']:s['table'] for s in api(f'competitions/{cid}/standings')['standings']}
        except Exception:tables[cid]={};coverage['standings_unavailable'].append(cid)
       table=tables[cid]
       form,elo,learned,score_fit=domestic_history.get(cid,({},{},None,dict(rho=-.08,sample=0,tested=0,accepted=False)))
       pred=rates(table.get('TOTAL',[]),h['id'],a['id'],table.get('HOME'),table.get('AWAY'),form,elo,learned=learned,score_rho=score_fit['rho'])
       if pred and datetime.datetime.fromisoformat(m['utcDate'].replace('Z','+00:00'))>captured:
        coverage['domestic_predictions']+=1
        coverage['with_recent_form']+=int(any(len(form.get(t,[]))>=3 for t in (h['id'],a['id'])))
        coverage['with_form_both']+=int(all(len(form.get(t,[]))>=3 for t in (h['id'],a['id'])))
        coverage['with_elo']+=int(all(t in elo for t in (h['id'],a['id'])) and elo[h['id']]!=elo[a['id']])
      score=m.get('score',{}).get('fullTime') or {'home':None,'away':None};result='' if score['home'] is None else f" • {score['home']} - {score['away']}"
      title=escape(str(h['name'])+' — '+str(a['name']))
      logos=''.join('<img loading="lazy" width="32" height="32" alt="" src="'+escape(t['crest'],quote=True)+'">' for t in (h,a) if str(t.get('crest','')).startswith('https://'))
      local=datetime.datetime.fromisoformat(m['utcDate'].replace('Z','+00:00')).astimezone(ZoneInfo('Europe/Paris'))
      detail=escape(c['name']+' • '+local.strftime('%d/%m %H:%M')+' Paris • '+('À venir' if m['status'] in ('TIMED','SCHEDULED') else m['status'])+result)
      labels=['1','N','2','+1,5 buts','+2,5 buts','BTTS','Score modal','1X','X2','12','-2,5 buts']
      selected=sorted([(k,v) for k,v in zip(labels,pred or []) if isinstance(v,int) and v>=80],key=lambda x:x[1],reverse=True)[:1]
      body=''.join(f'<span>{k}<b>{v}{"%" if isinstance(v,int) else ""}</b></span>' for k,v in selected) if pred else '<small>Pas de prévision disponible</small>'
      records.append(dict(home=h['name'],away=a['name'],home_crest=h.get('crest'),away_crest=a.get('crest'),match=title,league=c['name'],date=str(local.date()),hour=local.strftime('%H:%M'),status=m['status'],match_id=m['id'],final_score=score,probabilities=None))
      records[-1].update(kickoff_utc=local.astimezone(datetime.timezone.utc).isoformat(),display_markets={},telegram_picks={})
      def club(t):
       crest=str(t.get('crest') or '')
       img='<img loading="lazy" alt="" src="'+escape(crest,quote=True)+'">' if crest.startswith('https://') else '<i>⚽</i>'
       return '<div class="club">'+img+'<strong>'+escape(t.get('shortName') or t['name'])+'</strong></div>'
      matchup=club(h)+'<div class="versus">VS</div>'+club(a)
      league_name=escape(c['name'],quote=True)
      fr_rule=fr_eligibility(cid,c.get('round_slug'))
      records[-1]['fr_eligibility']=fr_rule
      fr_allowed='1' if fr_rule['status']=='eligible_competition' else '0'
      if m['status'] in ('TIMED','SCHEDULED') and local>datetime.datetime.now(PARIS):
       status_note='Analyse disponible dans les rubriques' if pred else 'Statistiques insuffisantes : aucun pronostic calculé'
       if pred and form:
        hf,af=form_profile(form.get(h['id'])),form_profile(form.get(a['id']))
        if hf['matches'] or af['matches']:status_note+=f' · Forme récente : {hf["matches"]} / {af["matches"]} matchs disponibles'
       analysis_html=''
       if pred:
        def team_detail(team,profile,venue):
         results=' · '.join(f"{r['outcome']} {r['for_goals']}-{r['against_goals']}" for r in profile['last_results']) or 'Statistiques récentes indisponibles'
         split=f"{venue['matches']} matchs · {venue['goals_for_per_match']} marqués / {venue['goals_against_per_match']} encaissés par match" if venue else 'Données domicile/extérieur indisponibles'
         return f'<p><strong>{escape(team)}</strong><br><small>{escape(results)}<br>{escape(split)}</small></p>'
        analysis_html='<details><summary>Analyse détaillée</summary>'+team_detail(h['name'],form_profile(form.get(h['id'])),venue_profile(table.get('HOME'),h['id']))+team_detail(a['name'],form_profile(form.get(a['id'])),venue_profile(table.get('AWAY'),a['id']))+f'<small>Buts moyens estimés : {pred[12]["home_mean"]:.2f} – {pred[12]["away_mean"]:.2f} · Absences et compositions non vérifiées.</small></details>'
       cards.append(f'<article data-category="fixtures" data-fr="{fr_allowed}" data-date="{local.date()}" data-league="{league_name}" data-max="0"><small>{detail}</small><div class="matchup">{matchup}</div><small>{status_note}</small>{analysis_html}</article>')
      if pred and m['status'] in ('TIMED','SCHEDULED') and local>datetime.datetime.now(ZoneInfo('Europe/Paris')):
       groups={'1x2':['1','N','2'],'goals':['+1,5 buts','+2,5 buts','-2,5 buts']}
       values=dict(zip(labels,pred))
       # Calibrate selected binary goal markets only; preserve coherent 1X2 and score distribution.
       model=load_calibration()
       for market in ('+1,5 buts','+2,5 buts','BTTS'):
        values[market]=calibrated_market(values[market],market,model)
       values['+2,5 buts']=min(values['+1,5 buts'],values['+2,5 buts'])
       values['-2,5 buts']=100-values['+2,5 buts']
       values['BTTS']=min(values['BTTS'],values['+1,5 buts'])
       records[-1]['market_probabilities']={k:v for k,v in values.items() if isinstance(v,int)}
       hf,af=form_profile(form.get(h['id'])),form_profile(form.get(a['id']))
       records[-1]['analysis']={'model_goals':pred[12],'home_form':hf if hf['matches'] else None,'away_form':af if af['matches'] else None,'home_venue':venue_profile(table.get('HOME'),h['id']),'away_venue':venue_profile(table.get('AWAY'),a['id']),'score_model':score_fit,'lineups_verified':False,'injuries_verified':False}
       eligible=sorted(((k,v) for k,v in values.items() if isinstance(v,int) and v>=80),key=lambda x:x[1],reverse=True)[:1]
       records[-1]['probabilities']=dict(eligible) or None
       for category,keys in groups.items():
        k,v=max(((k,values[k]) for k in keys),key=lambda x:x[1])
        records[-1]['display_markets'][category]={'selection':k,'probability':v}
        if v>=(70 if category=='1x2' else 80):records[-1]['telegram_picks']['1X2' if category=='1x2' else 'GOALS']=(v,k)
        cards.append(f'<article data-category="{category}" data-fr="{fr_allowed}" data-date="{local.date()}" data-league="{league_name}" data-max="{v}"><small>{detail}</small><div class="matchup">{matchup}</div><section><small>{"ISSUE LA PLUS PROBABLE" if category=="1x2" else "MEILLEURE SÉLECTION"}</small><span>{k}<b>{v}%</b></span></section></article>')
       cards.append(f'<article data-category="btts" data-fr="{fr_allowed}" data-date="{local.date()}" data-league="{league_name}" data-max="{values["BTTS"]}"><small>{detail}</small><div class="matchup">{matchup}</div><section><small>LES DEUX ÉQUIPES MARQUENT</small><span>BTTS Oui<b>{values["BTTS"]}%</b></span></section></article>')
       records[-1]['display_markets']['btts']={'selection':'Oui','probability':values['BTTS']}
       records[-1]['display_markets']['score']=[dict(selection=k,probability=v) for k,v in pred[11]]
       score_options="".join(f"<span>{escape(k)}<b>{v}%</b></span>" for k,v in pred[11])
       cards.append(f'<article data-category="score" data-fr="{fr_allowed}" data-date="{local.date()}" data-league="{league_name}" data-max="{pred[11][0][1]}"><small>{detail}</small><div class="matchup">{matchup}</div><section><small>TOP 3 SCORES · ESTIMATIONS</small>{score_options}</section></article>')
       if cid in DOMESTIC_CODES:
        if cid not in scorers:
         try:scorers[cid]=api(f'competitions/{cid}/scorers?limit=50').get('scorers',[])
         except Exception as e:
          scorers[cid]=[];coverage['scorers_unavailable'].append(cid);print('Scorers unavailable:',cid,getattr(e,'code',type(e).__name__),flush=True)
        candidates=[]
        for player in scorers[cid]:
         if player.get('team',{}).get('id') not in (h['id'],a['id']):continue
         n=player.get('playedMatches');g=player.get('goals')
         if not isinstance(n,int) or n<5 or not isinstance(g,int) or g<1:continue
         # Shrink small samples and adjust for opponent defensive record.
         team_id=player.get('team',{}).get('id')
         rows=tables.get(cid,{}).get('TOTAL',[])
         row=next((x for x in rows if x['team']['id']==team_id and x['playedGames']>=5),None)
         season_rate=row['goalsFor']/row['playedGames'] if row else 0
         team_expected=pred[12]['home_mean' if team_id==h['id'] else 'away_mean']
         probability=scorer_probability(g,n,team_expected,season_rate)
         name=player.get('player',{}).get('name','')
         if probability is not None and name:candidates.append((probability,name,g,n))
        if candidates:
         p,name,g,n=max(candidates)
         records[-1]['display_markets']['scorer']={'selection':name,'probability':p,'conditional_on_playing':True}
         if p>=35:records[-1]['telegram_picks']['BUTEURS']=(p,name+' marque (si participation)')
         cards.append(f'<article data-category="scorer" data-fr="{fr_allowed}" data-date="{local.date()}" data-league="{league_name}" data-max="{p}"><small>{detail}</small><div class="matchup">{matchup}</div><section><small>ESTIMATION SI LE JOUEUR PARTICIPE</small><span>{escape(name)}<b>{p}%</b></span><small>{g} buts en {n} matchs · titularisation non confirmée</small></section></article>')
  
  
    except Exception as e:errors.append('Source indisponible : '+(str(e.code) if isinstance(e,urllib.error.HTTPError) else type(e).__name__))
    if not errors:
     with snapshot_lock:snapshot=(cards,errors,records,coverage,captured,today,end)
     print('Snapshot ready:',len(records),'matches',flush=True)
    else:print('Snapshot incomplete:',errors,flush=True)
  except Exception as e:print('Snapshot refresh failed:',type(e).__name__,flush=True)
  time.sleep(300)

if __name__=='__main__':
 assert predict(1,1)[0]==predict(1,1)[2]
 for h,a in ((.15,.15),(1,1),(3,.5),(.5,3),(5,5)):
  q=predict(h,a)
  assert abs(sum(q[:3])-100)<=1 and all(0<=v<=100 for k,v in q[11])
  assert q[11][0][0]==q[6]
 assert abs(predict(1,1)[4]+predict(1,1)[10]-100)<=1
 server=ThreadingHTTPServer(('0.0.0.0',int(os.getenv('PORT','10000'))),Handler)
 threading.Thread(target=refresh_snapshot,daemon=True).start()
 threading.Thread(target=refresh_archives,daemon=True).start()
 server.serve_forever()
