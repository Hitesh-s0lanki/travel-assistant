export async function POST(request: Request) {
  if (request.headers.get("content-type")?.split(";")[0] !== "application/json") {
    return Response.json({ detail: "Expected a JSON request." }, { status: 415 });
  }

  const apiUrl = process.env.RAILWAY_API_URL || "http://127.0.0.1:8000";

  try {
    const upstream = await fetch(`${apiUrl.replace(/\/+$/, "")}/chat`, {
      method: "POST",
      headers: { "Content-Type": "application/json", Accept: "text/event-stream" },
      body: await request.text(),
      signal: request.signal,
      cache: "no-store",
    });

    const headers = new Headers({
      "Cache-Control": "no-cache, no-transform",
      "X-Accel-Buffering": "no",
    });

    for (const name of ["Content-Type", "X-Request-ID"]) {
      const value = upstream.headers.get(name);
      if (value) headers.set(name, value);
    }

    return new Response(upstream.body, { status: upstream.status, headers });
  } catch {
    if (request.signal.aborted) return new Response(null, { status: 499 });

    return Response.json(
      { detail: "Could not connect to the travel API. Check that FastAPI is running." },
      { status: 502 },
    );
  }
}
