
export default async (req) => {
  const token = process.env.FOOTBALL_DATA_TOKEN;

  const json = (data, status = 200) =>
    new Response(JSON.stringify(data), {
      status,
      headers: {
        "Content-Type": "application/json",
        "Cache-Control": status === 200
          ? "public, max-age=900"
          : "no-store"
      }
    });

  if (!token) {
    return json({ error: "API non configuree" }, 500);
  }

  const url = new URL(req.url);
  const competition = url.searchParams.get("competition");
  const homeId = Number(url.searchParams.get("home"));
  const awayId = Number(url.searchParams.get("away"));

  if (!competition ||
      !/^[A-Z0-9]{2,6}$/.test(competition) ||
      !homeId || !awayId || homeId === awayId) {
    return json({ error: "Parametres invalides" }, 400);
  }

  try {
    const response = await fetch(
      `https://api.football-data.org/v4/competitions/${competition}/standings`,
      {
        headers: {
          "X-Auth-Token": token
        }
      }
    );

    if (!response.ok) {
      return json({
        error: "Classement indisponible",
        apiStatus: response.status
      }, response.status);
    }

    const data = await response.json();

    const total = data.standings?.find(
      s => s.type === "TOTAL"
    )?.table || [];

    const homeTable = data.standings?.find(
      s => s.type === "HOME"
    )?.table || total;

    const awayTable = data.standings?.find(
      s => s.type === "AWAY"
    )?.table || total;

    const home = homeTable.find(
      t => t.team.id === homeId
    );

    const away = awayTable.find(
      t => t.team.id === awayId
    );

    if (!home || !away ||
        home.playedGames < 5 ||
        away.playedGames < 5) {
      return json({
        error: "Donnees insuffisantes"
      }, 422);
    }

    const games = total.reduce(
      (s, t) => s + t.playedGames, 0
    );

    const goals = total.reduce(
      (s, t) => s + t.goalsFor, 0
    );

    const average = games > 0
      ? goals / games
      : 1.35;

    const rate = (goals, played) =>
      (goals + 5 * average) / (played + 5);

    const clamp = n =>
      Math.max(0.15, Math.min(5, n));

    const homeAttack = rate(
      home.goalsFor, home.playedGames
    );

    const homeDefence = rate(
      home.goalsAgainst, home.playedGames
    );

    const awayAttack = rate(
      away.goalsFor, away.playedGames
    );

    const awayDefence = rate(
      away.goalsAgainst, away.playedGames
    );

    const homeGoals = clamp(
      (homeAttack + awayDefence) / 2
    );

    const awayGoals = clamp(
      (awayAttack + homeDefence) / 2
    );

    function poisson(k, lambda) {
      let factorial = 1;

      for (let i = 2; i <= k; i++) {
        factorial *= i;
      }

      return Math.exp(-lambda) *
        Math.pow(lambda, k) / factorial;
    }

    let win = 0;
    let draw = 0;
    let loss = 0;

    let bestScore = "0-0";
    let bestProbability = 0;

    for (let h = 0; h <= 20; h++) {
      for (let a = 0; a <= 20; a++) {

        const p =
          poisson(h, homeGoals) *
          poisson(a, awayGoals);

        if (h > a) win += p;
        else if (h === a) draw += p;
        else loss += p;

        if (p > bestProbability) {
          bestProbability = p;
          bestScore = `${h}-${a}`;
        }
      }
    }

    const sum = win + draw + loss;

    const homeWin = Math.round(
      win / sum * 100
    );

    const drawChance = Math.round(
      draw / sum * 100
    );

    const awayWin =
      100 - homeWin - drawChance;

    return json({
      home: home.team.name,
      away: away.team.name,

      homeWin,
      draw: drawChance,
      awayWin,

      expectedHomeGoals:
        Number(homeGoals.toFixed(2)),

      expectedAwayGoals:
        Number(awayGoals.toFixed(2)),

      predictedScore: bestScore,

      homePosition: total.find(
        t => t.team.id === homeId
      )?.position ?? null,

      awayPosition: total.find(
        t => t.team.id === awayId
      )?.position ?? null,

      homePlayed: home.playedGames,
      awayPlayed: away.playedGames,

      model: "Poisson V1",
      validated: false,

      warning:
        "Estimation statistique non validee."
    });

  } catch (error) {
    return json({
      error: "Impossible de calculer la prediction"
    }, 500);
  }
};
