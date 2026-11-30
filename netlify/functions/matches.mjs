
export default async (req) => {
  const token = process.env.FOOTBALL_DATA_TOKEN;

  if (!token) {
    return new Response(
      JSON.stringify({
        error: "Token API manquant. Ajoute FOOTBALL_DATA_TOKEN dans Netlify."
      }),
      {
        status: 500,
        headers: { "content-type": "application/json" }
      }
    );
  }

  const url = new URL(req.url);
  const days = Math.min(
    7,
    Math.max(1, Number(url.searchParams.get("days") || 7))
  );

  const from = new Date();
  const to = new Date(from.getTime() + days * 86400000);

  const dateFrom = from.toISOString().slice(0, 10);
  const dateTo = to.toISOString().slice(0, 10);

  const api = `https://api.football-data.org/v4/matches?dateFrom=${dateFrom}&dateTo=${dateTo}`;

  const response = await fetch(api, {
    headers: { "X-Auth-Token": token }
  });

  const data = await response.json();

  if (!response.ok) {
    return new Response(
      JSON.stringify({
        error: data.message || `Football API error ${response.status}`
      }),
      {
        status: response.status,
        headers: { "content-type": "application/json" }
      }
    );
  }

  return new Response(
    JSON.stringify({ matches: data.matches || [] }),
    {
      headers: {
        "content-type": "application/json",
        "cache-control": "public, max-age=300"
      }
    }
  );
};
