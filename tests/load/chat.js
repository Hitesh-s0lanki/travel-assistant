import { check } from 'k6';
import http from 'k6/http';

const baseURL = (__ENV.BASE_URL || 'http://127.0.0.1:8000').replace(/\/$/, '');
const headers = { 'Content-Type': 'application/json', Accept: 'text/event-stream' };
const vus = Number(__ENV.VUS || 5);
const iterations = Number(__ENV.ITERATIONS || 10);

export const options = {
  scenarios: {
    chat: {
      executor: 'per-vu-iterations',
      vus,
      iterations,
      maxDuration: '1m',
    },
  },
  thresholds: {
    http_req_failed: ['rate==0'],
    checks: ['rate==1'],
    iterations: [`count==${vus * iterations}`],
    'http_req_duration{name:chat}': ['p(95)<1000'],
  },
};

function turn(payload) {
  const response = http.post(`${baseURL}/chat`, JSON.stringify(payload), {
    headers,
    tags: { name: 'chat' },
    timeout: '5s',
  });
  const events = (response.body || '').replace(/\r\n/g, '\n').trim().split('\n\n');
  const session = events[0].match(/^event: session\ndata: (.+)$/);
  let conversationID = null;
  if (session) {
    try {
      conversationID = JSON.parse(session[1])?.conversation_id;
    } catch {
      // An invalid session event fails the conversation ID check below.
    }
  }
  check(response, {
    'chat returned HTTP 200 and SSE': (res) =>
      res.status === 200 && (res.headers['Content-Type'] || '').startsWith('text/event-stream'),
    'chat returned a conversation ID': () => typeof conversationID === 'string' && conversationID.length > 0,
    'chat returned reply text and completed without an error': () =>
      events.some((event) => event.startsWith('event: text\n')) &&
      !events.some((event) => event.startsWith('event: error\n')) &&
      events.at(-1).startsWith('event: done\n'),
  });
  return conversationID;
}

export default function () {
  const conversationID = turn({ message: 'What date is tomorrow for my train?' });
  if (conversationID) {
    const followUp = turn({ message: 'Continue the trip', conversation_id: conversationID });
    check(followUp, { 'follow-up retained the conversation': (id) => id === conversationID });
  }
}
