import os,json,datetime as dt,types,time,urllib.error,contextlib,io,pathlib,textwrap
from unittest.mock import patch
workflow=pathlib.Path(__file__).resolve().parents[1]/'.github/workflows/footvision-morning.yml'
src=textwrap.dedent(workflow.read_text().split("python - <<'PY'\n",1)[1].rsplit('\n          PY',1)[0])
T=dt.timezone.utc
today='2026-12-26'
base=dt.datetime.fromisoformat('2026-12-26T22:54:54+00:00')
archive={'date':today,'picks':[{'id':562029},{'id':'espn-401878906'}]}
claim=today+'-recap.json'
def run_case(name,responses,expected,*,start=base,prior=False,ambiguous=False,archive_override=None,morning=False):
    ns={'__name__':'not_main'}
    exec(compile(src,'workflow','exec'),ns)
    elapsed=0.; events=[]; state={today+'-picks.json':archive if archive_override is None else archive_override}
    if morning:state={}
    if prior:state[claim]={'run':'past'}
    class FakeDateTime(dt.datetime):
        @classmethod
        def now(cls,tz=None):
            value=start+dt.timedelta(seconds=elapsed)
            return value.astimezone(tz) if tz else value.replace(tzinfo=None)
    ns['datetime']=types.SimpleNamespace(datetime=FakeDateTime,timedelta=dt.timedelta,timezone=dt.timezone,time=dt.time)
    def advance(s):
        nonlocal elapsed
        elapsed+=s
    def get(url,headers=None,data=None,method=None,timeout=20):
        if url.endswith('/health'):events.append('health');return b'ok; telegram=workflow-only'
        assert url.endswith('/api/predictions') and method in (None,'GET')
        assert 0<timeout<=10
        i=events.count('get')
        events.append('get')
        response=responses[min(i,len(responses)-1)]
        if response=='timeout':advance(timeout);raise TimeoutError()
        if response=='503':raise urllib.error.HTTPError(url,503,'cold',None,None)
        now=FakeDateTime.now(T)
        if response=='ready_after_gap' and elapsed<14.6:raise urllib.error.HTTPError(url,503,'cold',None,None)
        returned={'ready':True,'errors':[],'model_coverage':{'source_warnings':[]},'generated_at_utc':now.isoformat(),'matches':[{'match_id':'562029','date':today,'status':'FINISHED'},{'match_id':'espn-401878906','date':today,'status':'TIMED'}]}
        if response=='stale':returned['generated_at_utc']=(now-dt.timedelta(seconds=1801)).isoformat()
        if response=='future':returned['generated_at_utc']=(now+dt.timedelta(seconds=1)).isoformat()
        if response=='missing':returned['matches'].pop()
        if response=='wrong_day':returned['matches'][1]['date']='2026-12-27'
        if response=='warnings':returned['model_coverage']['source_warnings']=['source unavailable']
        if response=='not_ready':returned['ready']=False
        return json.dumps(returned).encode()
    def read_state(path):return state.get(path)
    def create_state(path,payload):
        if path in state:return False
        state[path]=payload
        if path==claim:events.append('claim')
        return True
    def post(day,mode,receipt):
        events.append('post')
        if ambiguous:raise TimeoutError()
        return {'date':day,'mode':mode,'message_id':95,'calibration':{}}
    ns.update(get=get,read_state=read_state,create_state=create_state,make_post=post)
    if morning:
        ns['check_preview']=lambda today: events.append('preview') or True
        ns['export_predictions']=lambda: events.append('snapshot')
        def morning_post(day,mode,receipt):
            events.append('post');return {'date':day,'mode':mode,'message_id':95,'picks':[1,2],'combo_status':'ok'}
        ns['make_post']=morning_post
    with patch.dict(os.environ,{'GITHUB_EVENT_NAME':'schedule','GITHUB_RUN_ID':'mock','TELEGRAM_BOT_TOKEN':'fake'}),patch.object(time,'monotonic',lambda:elapsed),patch.object(time,'sleep',advance),contextlib.redirect_stdout(io.StringIO()):
        try:ns['main']()
        except RuntimeError as e:
            if not ambiguous:raise
            assert 'claim retained' in str(e)
        if ambiguous:ns['main']()
    actual=(events.count('claim'),events.count('post'))
    assert actual==expected,(name,actual,events)
    if not morning:assert elapsed<=90.00001
    if expected==(1,1) and not ambiguous:assert today+'-recap-confirmed.json' in state
    if ambiguous:assert claim in state and today+'-recap-confirmed.json' not in state
    if morning:assert events==['preview','snapshot','health','post'],events
    print(name,actual,round(elapsed,2),'seconds',events)

def test_recap_workflow():
    run_case('observed 14.6 sec cold gap, two fixture ID formats', ['ready_after_gap'],(1,1))
    run_case('persistent 503',['503'],(0,0))
    run_case('bounded socket timeout',['timeout'],(0,0))
    run_case('stale',['stale'],(0,0))
    run_case('future stamp',['future'],(0,0))
    run_case('missing archived fixture',['missing'],(0,0))
    run_case('wrong date row',['wrong_day'],(0,0))
    run_case('source warning',['warnings'],(0,0))
    run_case('not ready',['not_ready'],(0,0))
    run_case('late dispatch',['ready'],(0,0),start=dt.datetime.fromisoformat('2026-12-26T22:59:30+00:00'))
    run_case('prior reservation',['ready'],(0,0),prior=True)
    run_case('ambiguous outcome retains claim and prevents retry',['ready'],(1,1),ambiguous=True)
    run_case('invalid receipt',['ready'],(0,0),archive_override={'date':'2026-12-25','picks':[{'id':562029}]})
    run_case('morning unchanged',['ready'],(0,1),start=dt.datetime.fromisoformat('2026-12-26T07:30:00+00:00'),morning=True)
    print('All 14 full-workflow mock cases passed; no network, claims, or messages sent.')

if __name__=='__main__':
    test_recap_workflow()
