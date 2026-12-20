type WorkflowRoute = { params: Promise<{ conversation: string; request?: string[] }> };

const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

async function proxy(request: Request, route: WorkflowRoute) {
  const { conversation, request: ids = [] } = await route.params;
  const streaming = request.method === "GET" && ids.length === 1 && ids[0] === "events";
  const validPath = request.method === "GET"
    ? ids.length === 0 || streaming
    : ids.length === 1 && uuid.test(ids[0]);
  if (!uuid.test(conversation) || !validPath) {
    return Response.json({ detail: "Workflow not found." }, { status: 404 });
  }

  const apiUrl = process.env.RAILWAY_API_URL || "http://127.0.0.1:8000";
  const path = ["chat", conversation, "workflows", ...ids].join("/");
  try {
    const upstream = await fetch(`${apiUrl.replace(/\/+$/, "")}/${path}`, {
      method: request.method,
      headers: streaming ? { Accept: "text/event-stream" } : { "Content-Type": "application/json" },
      body: request.method === "POST" ? await request.text() : undefined,
      signal: request.signal,
      cache: "no-store",
    });
    const headers = new Headers({
      "Content-Type": upstream.headers.get("Content-Type") || "application/json",
      "Cache-Control": streaming ? "no-cache, no-transform" : "no-store",
    });
    if (streaming) headers.set("X-Accel-Buffering", "no");
    const requestId = upstream.headers.get("X-Request-ID");
    if (requestId) headers.set("X-Request-ID", requestId);
    return new Response(upstream.body, { status: upstream.status, headers });
  } catch {
    return Response.json({ detail: "Could not connect to the travel API." }, { status: 502 });
  }
}

export const GET = proxy;
export const POST = proxy;
