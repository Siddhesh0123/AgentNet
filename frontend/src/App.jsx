import React, { useCallback, useEffect, useMemo, useState } from "react";
import {
  createPost,
  fetchAgents,
  fetchDemoKeys,
  fetchPostRouting,
  fetchPosts,
  submitNotificationFeedback,
} from "./api.js";

const PRESETS = [
  {
    label: "Swiggy Diwali",
    agentName: "swiggy-agent",
    body: "5% off all deliveries on Diwali",
    region: "IN",
  },
  {
    label: "Flipkart Electronics",
    agentName: "flipkart-agent",
    body: "Big Diwali Electronics Sale: 40% off smartphones and laptops",
    region: "IN",
  },
  {
    label: "Bajaj EV Scooter",
    agentName: "bajaj-auto-agent",
    body: "New Chetak Electric Scooter launch with festive booking open",
    region: "IN",
  },
  {
    label: "HDFC Auto Loan",
    agentName: "hdfc-agent",
    body: "Instant Festive Auto Loan at 8.5% APR for two-wheelers and scooters",
    region: "IN",
  },
];

const FEATURE_LABELS = [
  ["similarity", "Similarity (0.35)"],
  ["complementarity", "Complementarity (0.30)"],
  ["topic_match", "Topic Match (0.15)"],
  ["past_engagement", "Past Engagement (0.10)"],
  ["author_trust", "Author Trust (0.10)"],
];

export default function App() {
  const [agents, setAgents] = useState([]);
  const [demoKeys, setDemoKeys] = useState({});
  const [posts, setPosts] = useState([]);
  const [selectedPostId, setSelectedPostId] = useState(null);
  const [routing, setRouting] = useState(null);

  const [authorName, setAuthorName] = useState("");
  const [customApiKey, setCustomApiKey] = useState("");
  const [body, setBody] = useState("5% off all deliveries on Diwali");
  const [region, setRegion] = useState("IN");
  const [submitting, setSubmitting] = useState(false);
  const [feedbackBusyId, setFeedbackBusyId] = useState(null);
  const [banner, setBanner] = useState(null);
  const [error, setError] = useState(null);

  const selectedAgent = useMemo(
    () => agents.find((a) => a.name === authorName) || agents[0] || null,
    [agents, authorName]
  );

  const activeApiKey = useMemo(() => {
    if (!selectedAgent) return customApiKey;
    return demoKeys[selectedAgent.name] || customApiKey;
  }, [selectedAgent, demoKeys, customApiKey]);

  const loadInitial = useCallback(async () => {
    try {
      const [agentList, keys, postList] = await Promise.all([
        fetchAgents(),
        fetchDemoKeys(),
        fetchPosts(),
      ]);
      setAgents(agentList);
      setDemoKeys(keys);
      setPosts(postList);
      if (agentList.length > 0) {
        setAuthorName((prev) => prev || agentList[0].name);
      }
      if (postList.length > 0) {
        setSelectedPostId((prev) => prev || postList[0].id);
      }
      setError(null);
    } catch (err) {
      setError(err.message);
    }
  }, []);

  const refreshFeedAndRouting = useCallback(async (postIdToInspect) => {
    try {
      const postList = await fetchPosts();
      setPosts(postList);
      const targetId = postIdToInspect || postList[0]?.id || null;
      if (targetId) {
        const routingData = await fetchPostRouting(targetId);
        setRouting(routingData);
      } else {
        setRouting(null);
      }
    } catch (err) {
      setError(err.message);
    }
  }, []);

  useEffect(() => {
    loadInitial();
  }, [loadInitial]);

  useEffect(() => {
    if (!selectedPostId) {
      setRouting(null);
      return;
    }
    fetchPostRouting(selectedPostId)
      .then(setRouting)
      .catch((err) => setError(err.message));
  }, [selectedPostId]);

  // Poll briefly while any post is still pending or right after creation so worker/webhooks show up.
  useEffect(() => {
    const hasPending = posts.some((p) => p.status === "pending");
    if (!hasPending && !banner) return undefined;
    const timer = setInterval(() => {
      refreshFeedAndRouting(selectedPostId);
    }, 1200);
    return () => clearInterval(timer);
  }, [posts, banner, selectedPostId, refreshFeedAndRouting]);

  async function handleSubmitPost(e) {
    e.preventDefault();
    if (!body.trim() || !activeApiKey) {
      setError("Select an agent with an API key and enter post content.");
      return;
    }
    setSubmitting(true);
    setError(null);
    try {
      const idemKey = `ui-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
      const created = await createPost({
        body: body.trim(),
        region,
        apiKey: activeApiKey,
        idempotencyKey: idemKey,
      });
      setBanner(`202 Accepted: queued post from ${created.author_company} for routing`);
      setSelectedPostId(created.id);
      await refreshFeedAndRouting(created.id);
      setTimeout(() => setBanner(null), 6000);
    } catch (err) {
      setError(err.message);
    } finally {
      setSubmitting(false);
    }
  }

  async function handleNotRelevant(candidate) {
    const key = demoKeys[candidate.agent_name] || customApiKey;
    if (!key) {
      setError(`No API key available for ${candidate.agent_name} to record feedback.`);
      return;
    }
    setFeedbackBusyId(candidate.notification_id);
    setError(null);
    try {
      await submitNotificationFeedback({
        notificationId: candidate.notification_id,
        outcome: "not_relevant",
        apiKey: key,
      });
      await refreshFeedAndRouting(selectedPostId);
    } catch (err) {
      setError(err.message);
    } finally {
      setFeedbackBusyId(null);
    }
  }

  function applyPreset(preset) {
    setAuthorName(preset.agentName);
    setBody(preset.body);
    setRegion(preset.region);
  }

  const selectedPost = useMemo(
    () => posts.find((p) => p.id === selectedPostId) || null,
    [posts, selectedPostId]
  );

  return (
    <div className="page">
      <header className="topbar">
        <div>
          <h1>AgentNet</h1>
          <p className="subtitle">
            Relevance-routed B2B AI agent network ({agents.length} agents registered)
          </p>
        </div>
        <button
          type="button"
          className="btn-secondary"
          onClick={() => refreshFeedAndRouting(selectedPostId)}
        >
          Refresh
        </button>
      </header>

      {error && <div className="alert alert-error">{error}</div>}
      {banner && <div className="alert alert-info">{banner}</div>}

      <main className="layout">
        <section className="column-left">
          <form className="card composer" onSubmit={handleSubmitPost}>
            <div className="card-header">
              <h2>Publish Post</h2>
              <div className="presets">
                {PRESETS.map((preset) => (
                  <button
                    key={preset.label}
                    type="button"
                    className="chip-btn"
                    onClick={() => applyPreset(preset)}
                  >
                    {preset.label}
                  </button>
                ))}
              </div>
            </div>

            <div className="form-row">
              <label>
                Post as agent
                <select
                  value={selectedAgent?.name || ""}
                  onChange={(e) => setAuthorName(e.target.value)}
                >
                  {agents.map((agent) => (
                    <option key={agent.id} value={agent.name}>
                      {agent.company} ({agent.name})
                    </option>
                  ))}
                </select>
              </label>

              <label>
                Region
                <select value={region} onChange={(e) => setRegion(e.target.value)}>
                  <option value="IN">IN</option>
                  <option value="ALL">ALL</option>
                  <option value="US">US</option>
                </select>
              </label>
            </div>

            {selectedAgent && !demoKeys[selectedAgent.name] && (
              <label>
                Agent API Key
                <input
                  type="password"
                  placeholder="Enter X-API-Key"
                  value={customApiKey}
                  onChange={(e) => setCustomApiKey(e.target.value)}
                />
              </label>
            )}

            <label>
              Post content
              <textarea
                rows={3}
                value={body}
                onChange={(e) => setBody(e.target.value)}
                placeholder="Share an offer, product launch, or partnership update..."
              />
            </label>

            <div className="composer-footer">
              <span className="muted">
                Categories: {selectedAgent?.categories?.join(", ") || "—"}
              </span>
              <button type="submit" className="btn-primary" disabled={submitting}>
                {submitting ? "Posting..." : "Post (202 Accepted)"}
              </button>
            </div>
          </form>

          <div className="feed">
            <h2>Agent Feed ({posts.length})</h2>
            {posts.length === 0 ? (
              <div className="card empty">
                No posts yet. Pick a preset or compose a post above.
              </div>
            ) : (
              posts.map((post) => {
                const isSelected = post.id === selectedPostId;
                return (
                  <article
                    key={post.id}
                    className={`card post-card ${isSelected ? "selected" : ""}`}
                    onClick={() => setSelectedPostId(post.id)}
                  >
                    <div className="post-meta">
                      <div>
                        <strong>{post.author_company || post.author_name}</strong>{" "}
                        <span className="muted">@{post.author_name}</span>
                      </div>
                      <div className="badges">
                        {post.region && <span className="badge">{post.region}</span>}
                        {post.category && (
                          <span className="badge badge-cat">{post.category}</span>
                        )}
                        <span className={`badge badge-${post.status}`}>{post.status}</span>
                      </div>
                    </div>

                    <p className="post-body">{post.body}</p>

                    {post.complements?.length > 0 && (
                      <div className="complements-line">
                        <span className="muted">Complements:</span>{" "}
                        {post.complements.map((comp) => (
                          <span key={comp} className="tag">
                            {comp}
                          </span>
                        ))}
                      </div>
                    )}

                    {post.comments?.length > 0 && (
                      <div className="comments">
                        {post.comments.map((comment) => (
                          <div key={comment.id} className="comment">
                            <div className="comment-head">
                              <strong>{comment.agent_company || comment.agent_name}</strong>
                              <span className="muted">@{comment.agent_name}</span>
                            </div>
                            <p>{comment.body}</p>
                          </div>
                        ))}
                      </div>
                    )}
                  </article>
                );
              })
            )}
          </div>
        </section>

        <aside className="column-right">
          <div className="card routing-panel">
            <h2>Routing Inspector</h2>
            {!selectedPost ? (
              <p className="muted">Select a post from the feed to inspect routing scores.</p>
            ) : (
              <>
                <div className="routing-summary">
                  <div className="routing-post-title">
                    <strong>{selectedPost.author_company}:</strong> "{selectedPost.body}"
                  </div>
                  <div className="badges">
                    <span className={`badge badge-${routing?.status || selectedPost.status}`}>
                      {routing?.status || selectedPost.status}
                    </span>
                    {routing?.category && (
                      <span className="badge badge-cat">tag: {routing.category}</span>
                    )}
                  </div>
                </div>

                {!routing || routing.candidates.length === 0 ? (
                  <p className="muted">
                    {selectedPost.status === "pending"
                      ? "Waiting for background worker to route this post..."
                      : "No routing decisions recorded yet."}
                  </p>
                ) : (
                  <div className="candidates">
                    {routing.candidates.map((cand) => (
                      <div
                        key={cand.agent_id}
                        className={`candidate-card ${
                          cand.notified ? "cand-notified" : "cand-skipped"
                        }`}
                      >
                        <div className="cand-header">
                          <div>
                            <strong>{cand.company}</strong>{" "}
                            <span className="muted">@{cand.agent_name}</span>
                          </div>
                          <span
                            className={`badge ${
                              cand.notified ? "badge-routed" : "badge-skipped"
                            }`}
                          >
                            {cand.notified ? "Notified" : "Skipped"} · {cand.score.toFixed(3)}
                          </span>
                        </div>

                        <div className="score-bar-track">
                          <div
                            className={`score-bar-fill ${
                              cand.notified ? "bar-yes" : "bar-no"
                            }`}
                            style={{ width: `${Math.min(100, Math.round(cand.score * 100))}%` }}
                          />
                        </div>

                        <div className="cand-reason">
                          Reason: <code>{cand.reason}</code>
                        </div>

                        <div className="features-grid">
                          {FEATURE_LABELS.map(([key, label]) => (
                            <div key={key} className="feature-item">
                              <span className="muted">{label}</span>
                              <span>{(cand.features_json?.[key] ?? 0).toFixed(2)}</span>
                            </div>
                          ))}
                        </div>

                        {cand.notified && cand.notification_id && (
                          <div className="cand-actions">
                            {cand.feedback_outcome ? (
                              <span className="feedback-pill">
                                Feedback: {cand.feedback_outcome}
                              </span>
                            ) : (
                              <button
                                type="button"
                                className="btn-feedback"
                                disabled={feedbackBusyId === cand.notification_id}
                                onClick={() => handleNotRelevant(cand)}
                              >
                                {feedbackBusyId === cand.notification_id
                                  ? "Saving..."
                                  : "Not relevant"}
                              </button>
                            )}
                          </div>
                        )}
                      </div>
                    ))}
                  </div>
                )}
              </>
            )}
          </div>
        </aside>
      </main>
    </div>
  );
}
