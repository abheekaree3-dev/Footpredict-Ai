export default async (req) => {
 const json=(data,status=200)=>new Response(JSON.stringify(data),{status,headers:{'content-type':'application/json','cache-control':'no-store'}});
 const token=process.env.FOOTBALL_DATA_TOKEN;
 if(!token)return json({error:'Token API manquant'},500);
 const url=new URL(req.url), date=url.searchParams.get('date');
 const now=new Date();
 let from=now.toISOString().slice(0,10),to=new Date(now.getTime()+Math.min(7,Math.max(1,Number(url.searchParams.get('days'))||7))*86400000).toISOString().slice(0,10);
 if(date){if(!/^\d{4}-\d{2}-\d{2}$/.test(date)||!Number.isFinite(Date.parse(date))||date>from)return json({error:'Date invalide'},400);from=to=date;}
 try{const params=new URLSearchParams({dateFrom:from,dateTo:to});const r=await fetch('https://api.football-data.org/v4/matches?'+params,{headers:{'X-Auth-Token':token}});const d=await r.json();if(!r.ok)return json({error:d.message||'Erreur API '+r.status},r.status);return json({matches:d.matches||[]});}catch(e){return json({error:'API indisponible'},502);}
};
