// k6 run -e API_KEY=... load/k6.js
import http from 'k6/http';
import { check } from 'k6';

export const options = { vus: 100, duration: '30s' };
http.setResponseCallback(http.expectedStatuses(200, 429));

export default function () {
  const port = __ITER % 2 ? 8000 : 8001; // spread load over both instances
  const res = http.get(`http://localhost:${port}/gateway/items`, {
    headers: { 'X-API-Key': __ENV.API_KEY },
  });
  check(res, { '200 or 429': (r) => r.status === 200 || r.status === 429 });
}
