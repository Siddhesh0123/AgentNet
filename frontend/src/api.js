const API_BASE = (import.meta.env.VITE_API_URL || "/api").replace(/\/+$/, "");

async function request(path, options = {}) {
  const response = await fetch(`${API_BASE}${path}`, {
    ...options,
    headers: {
      "Content-Type": "application/json",
      ...(options.headers || {}),
    },
  });
  if (!response.ok) {
    let detail = `Request failed (${response.status})`;
    try {
      const data = await response.json();
      detail = data.detail || detail;
    } catch {
      // ignore non-JSON error body
    }
    throw new Error(detail);
  }
  return response.json();
}

export function fetchAgents() {
  return request("/agents");
}

export async function fetchDemoKeys() {
  try {
    return await request("/demo/keys");
  } catch {
    return {};
  }
}

export function fetchPosts() {
  return request("/posts");
}

export function createPost({ body, region, apiKey, idempotencyKey }) {
  return request("/posts", {
    method: "POST",
    headers: {
      "X-API-Key": apiKey,
      ...(idempotencyKey ? { "Idempotency-Key": idempotencyKey } : {}),
    },
    body: JSON.stringify({
      body,
      region: region || null,
      idempotency_key: idempotencyKey || null,
    }),
  });
}

export function fetchPostRouting(postId) {
  return request(`/posts/${postId}/routing`);
}

export function submitNotificationFeedback({ notificationId, outcome, apiKey }) {
  return request(`/notifications/${notificationId}/feedback`, {
    method: "POST",
    headers: { "X-API-Key": apiKey },
    body: JSON.stringify({ outcome }),
  });
}
