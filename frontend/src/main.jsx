import React, { useEffect, useState } from 'react';
import { createRoot } from 'react-dom/client';

const API = import.meta.env.VITE_API_URL || 'http://127.0.0.1:8000';

function App() {
  const [token, setToken] = useState(localStorage.getItem('vn_token') || '');
  const [user, setUser] = useState(() => {
    try { return JSON.parse(localStorage.getItem('vn_user') || 'null'); } catch { return null; }
  });
  const [authMode, setAuthMode] = useState('login');
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [role, setRole] = useState('editor');
  const [notes, setNotes] = useState([]);
  const [query, setQuery] = useState('');
  const [selected, setSelected] = useState(null);
  const [title, setTitle] = useState('');
  const [content, setContent] = useState('');
  const [diff, setDiff] = useState('');
  const [error, setError] = useState('');

  const headers = token ? { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' } : { 'Content-Type': 'application/json' };

  const loadNotes = async (q = query) => {
    if (!token) return;
    const res = await fetch(`${API}/notes${q ? `?q=${encodeURIComponent(q)}` : ''}`, { headers });
    if (res.ok) setNotes(await res.json());
  };

  useEffect(() => { loadNotes(''); }, [token]);

  const submitAuth = async (e) => {
    e.preventDefault();
    setError('');
    const body = authMode === 'register' ? { username, password, role } : { username, password };
    const res = await fetch(`${API}/auth/${authMode}`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    const data = await res.json();
    if (!res.ok) { setError(data.detail || 'Authentication failed'); return; }
    localStorage.setItem('vn_token', data.access_token);
    localStorage.setItem('vn_user', JSON.stringify({ username: data.username, role: data.role }));
    setToken(data.access_token);
    setUser({ username: data.username, role: data.role });
  };

  const saveNote = async (e) => {
    e.preventDefault();
    setError('');
    const url = selected ? `${API}/notes/${selected.id}` : `${API}/notes`;
    const method = selected ? 'PUT' : 'POST';
    const res = await fetch(url, { method, headers, body: JSON.stringify({ title, content }) });
    const data = await res.json();
    if (!res.ok) { setError(data.detail || 'Save failed'); return; }
    setSelected(data);
    loadNotes();
    const revRes = await fetch(`${API}/notes/${data.id}/revisions`, { headers });
    if (revRes.ok) setDiff((await revRes.json()).latest_diff);
  };

  const openNote = async (n) => {
    setSelected(n);
    setTitle(n.title);
    setContent(n.content);
    const revRes = await fetch(`${API}/notes/${n.id}/revisions`, { headers });
    if (revRes.ok) setDiff((await revRes.json()).latest_diff);
  };

  const logout = () => {
    localStorage.removeItem('vn_token');
    localStorage.removeItem('vn_user');
    setToken('');
    setUser(null);
    setNotes([]);
    setSelected(null);
  };

  if (!token) {
    return (
      <main style={{ maxWidth: 420, margin: '60px auto', fontFamily: 'system-ui', padding: 20 }}>
        <h1>VaultNote Collab</h1>
        <p style={{ color: '#64748b' }}>RBAC Team Knowledge Base with Revision Diffs &amp; FTS5 Search</p>
        <form onSubmit={submitAuth} style={{ display: 'grid', gap: 10 }}>
          <input placeholder="Username" value={username} onChange={(e) => setUsername(e.target.value)} required />
          <input type="password" placeholder="Password (min 8 chars)" value={password} onChange={(e) => setPassword(e.target.value)} required />
          {authMode === 'register' && (
            <select value={role} onChange={(e) => setRole(e.target.value)}>
              <option value="viewer">Viewer</option>
              <option value="editor">Editor</option>
              <option value="admin">Admin</option>
            </select>
          )}
          {error && <div style={{ color: '#dc2626' }}>{error}</div>}
          <button type="submit">{authMode === 'login' ? 'Sign In' : 'Create Account'}</button>
        </form>
        <button type="button" style={{ marginTop: 10 }} onClick={() => setAuthMode(authMode === 'login' ? 'register' : 'login')}>
          {authMode === 'login' ? 'Need an account? Register' : 'Have an account? Sign In'}
        </button>
      </main>
    );
  }

  return (
    <main style={{ maxWidth: 1020, margin: '20px auto', fontFamily: 'system-ui', padding: 16 }}>
      <header style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
        <div>
          <h1 style={{ margin: 0 }}>VaultNote Collab</h1>
          <small>Signed in as <strong>{user?.username}</strong> ({user?.role})</small>
        </div>
        <button type="button" onClick={logout}>Sign Out</button>
      </header>
      <div style={{ display: 'grid', gridTemplateColumns: '280px 1fr', gap: 16, marginTop: 16 }}>
        <aside>
          <input placeholder="Full-text search..." value={query} onChange={(e) => { setQuery(e.target.value); loadNotes(e.target.value); }} style={{ width: '100%', marginBottom: 8 }} />
          <button type="button" onClick={() => { setSelected(null); setTitle(''); setContent(''); setDiff(''); }}>+ New Note</button>
          <ul style={{ listStyle: 'none', padding: 0 }}>
            {notes.map((n) => (
              <li key={n.id} style={{ marginTop: 6 }}>
                <button type="button" style={{ width: '100%', textAlign: 'left' }} onClick={() => openNote(n)}>
                  <strong>{n.title}</strong><br /><small>v{n.version} by {n.updated_by}</small>
                </button>
              </li>
            ))}
          </ul>
        </aside>
        <section>
          <form onSubmit={saveNote} style={{ display: 'grid', gap: 8 }}>
            <input placeholder="Note title" value={title} onChange={(e) => setTitle(e.target.value)} required />
            <textarea rows={10} placeholder="Write Markdown runbook or note..." value={content} onChange={(e) => setContent(e.target.value)} required />
            {error && <div style={{ color: '#dc2626' }}>{error}</div>}
            <button type="submit" disabled={user?.role === 'viewer'}>{selected ? 'Save Revision' : 'Create Note'}</button>
          </form>
          {diff && (
            <pre style={{ marginTop: 12, background: '#0f172a', color: '#e2e8f0', padding: 12, borderRadius: 8, overflowX: 'auto' }}>
              {diff}
            </pre>
          )}
        </section>
      </div>
    </main>
  );
}

createRoot(document.getElementById('root')).render(<App />);
