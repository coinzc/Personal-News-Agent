import React, { useCallback, useEffect, useRef, useState } from 'react'
import { createRoot } from 'react-dom/client'
import {
  Activity, ArrowUpRight, BookOpen, Calendar, Check, ChevronDown, ChevronRight,
  CircleAlert, Clock3, Download, FileText, FlaskConical, LayoutDashboard, LogIn,
  MessageSquareText, Newspaper, Pencil, Plus, Radio, RefreshCw, RotateCcw, Rss,
  Search, Send, ShieldCheck, SlidersHorizontal, Sparkles, Tag, Trash2, X,
} from 'lucide-react'
import './styles.css'

const API_KEY_STORAGE = 'personal-news-agent.admin-api-key'
const UNAUTHORIZED_EVENT = 'pna:unauthorized'
const CATEGORIES = ['AI', '科技', '编程', '财经', '商业', '国际', '科学']

function readStoredApiKey() {
  return localStorage.getItem(API_KEY_STORAGE) || sessionStorage.getItem(API_KEY_STORAGE) || ''
}

function writeStoredApiKey(value) {
  const next = value.trim()
  if (next) {
    localStorage.setItem(API_KEY_STORAGE, next)
    sessionStorage.setItem(API_KEY_STORAGE, next)
  } else {
    localStorage.removeItem(API_KEY_STORAGE)
    sessionStorage.removeItem(API_KEY_STORAGE)
  }
  return next
}

async function api(path, options = {}) {
  const headers = { Accept: 'application/json', ...(options.headers || {}) }
  const key = readStoredApiKey()
  if (key) headers['X-API-Key'] = key
  const response = await fetch(path, { ...options, headers })
  if (!response.ok) {
    if (response.status === 401) {
      window.dispatchEvent(new CustomEvent(UNAUTHORIZED_EVENT))
      throw new Error('管理密钥未填写或无效，请输入 ADMIN_API_KEY')
    }
    const body = await response.json().catch(() => ({}))
    throw new Error(body.detail || `请求失败（${response.status}）`)
  }
  return response.status === 204 ? null : response.json()
}

function App() {
  const [view, setView] = useState('overview')
  const [apiKey, setApiKey] = useState(() => readStoredApiKey())
  const [showKey, setShowKey] = useState(() => !readStoredApiKey())
  const [authError, setAuthError] = useState(false)
  const [authVersion, setAuthVersion] = useState(0)
  const [toast, setToast] = useState(null)
  const [askSeed, setAskSeed] = useState(null)

  const notify = useCallback((message, tone = 'success') => {
    setToast({ message, tone })
    window.setTimeout(() => setToast(null), 4000)
  }, [])

  const openAskWithPrompt = useCallback((prompt = '') => {
    if (prompt) {
      setAskSeed({ prompt, nonce: Date.now() })
    }
    setView('ask')
  }, [])

  useEffect(() => {
    const onUnauthorized = () => {
      setAuthError(true)
      setShowKey(true)
    }
    window.addEventListener(UNAUTHORIZED_EVENT, onUnauthorized)
    return () => window.removeEventListener(UNAUTHORIZED_EVENT, onUnauthorized)
  }, [])

  const saveKey = (value) => {
    const next = writeStoredApiKey(value)
    setApiKey(next)
    setAuthError(false)
    setShowKey(false)
    setAuthVersion((v) => v + 1)
  }

  return (
    <div className="app-shell">
      <aside className="sidebar">
        <div className="brand-mark">
          <span>PN</span>
          <div>
            <strong>新闻编辑台</strong>
            <small>PERSONAL NEWS AGENT</small>
          </div>
        </div>
        <nav className="main-nav" aria-label="主导航">
          <NavItem icon={<LayoutDashboard size={17} />} label="总览" active={view === 'overview'} onClick={() => setView('overview')} />
          <NavItem icon={<MessageSquareText size={17} />} label="情报问答" active={view === 'ask'} onClick={() => setView('ask')} />
          <NavItem icon={<Newspaper size={17} />} label="新闻" active={view === 'news'} onClick={() => setView('news')} />
          <NavItem icon={<Radio size={17} />} label="事件" active={view === 'events'} onClick={() => setView('events')} />
          <NavItem icon={<FileText size={17} />} label="早报" active={view === 'digest'} onClick={() => setView('digest')} />
          <NavItem icon={<Rss size={17} />} label="新闻源" active={view === 'sources'} onClick={() => setView('sources')} />
          <NavItem icon={<SlidersHorizontal size={17} />} label="偏好" active={view === 'preferences'} onClick={() => setView('preferences')} />
        </nav>
        <div className="sidebar-footer">
          <div className="status-dot online" />
          系统在线
          <span className="version">v0.4</span>
        </div>
      </aside>
      <main className="content">
        <header className="topbar">
          <div>
            <p className="kicker">NEWSROOM / {view.toUpperCase()}</p>
            <h1>{viewTitle(view)}</h1>
          </div>
          <div className="top-actions">
            <button className="icon-button" title="刷新当前视图" onClick={() => setAuthVersion((v) => v + 1)}>
              <RefreshCw size={17} />
            </button>
            <button className="key-button" onClick={() => setShowKey(true)}>
              <ShieldCheck size={15} />
              管理密钥 {apiKey ? <Check size={14} /> : <CircleAlert size={14} />}
            </button>
          </div>
        </header>
        {view === 'overview' && <Overview key={`ov-${authVersion}`} notify={notify} onNavigate={setView} onAsk={openAskWithPrompt} />}
        {view === 'ask' && <AskView key={`ask-${authVersion}`} notify={notify} seed={askSeed} onConsumeSeed={() => setAskSeed(null)} />}
        {view === 'news' && <NewsView key={`nw-${authVersion}`} notify={notify} />}
        {view === 'events' && <EventsView key={`ev-${authVersion}`} notify={notify} onAsk={openAskWithPrompt} />}
        {view === 'digest' && <DigestView key={`dg-${authVersion}`} notify={notify} onAsk={openAskWithPrompt} />}
        {view === 'sources' && <SourcesView key={`sr-${authVersion}`} notify={notify} />}
        {view === 'preferences' && <PreferencesView key={`pf-${authVersion}`} notify={notify} />}
      </main>
      {showKey && (
        <KeyModal
          value={apiKey}
          authError={authError}
          onSave={saveKey}
          onClose={() => setShowKey(false)}
        />
      )}
      {toast && (
        <div className={`toast ${toast.tone}`}>
          <span>{toast.tone === 'success' ? <Check size={15} /> : <CircleAlert size={15} />}</span>
          {toast.message}
        </div>
      )}
    </div>
  )
}

function viewTitle(view) {
  return {
    overview: '今日编辑台',
    ask: '情报问答',
    news: '新闻流',
    events: '事件聚合',
    digest: '每日早报',
    sources: '新闻源',
    preferences: '个人偏好',
  }[view]
}

function NavItem({ icon, label, active, onClick }) {
  return (
    <button className={`nav-item ${active ? 'active' : ''}`} onClick={onClick}>
      {icon}
      <span>{label}</span>
      {active && <ChevronRight size={14} />}
    </button>
  )
}

function Overview({ notify, onNavigate, onAsk }) {
  const [data, setData] = useState({ news: [], events: [], sources: [], digest: null, status: null })
  const [loading, setLoading] = useState(true)
  const [collecting, setCollecting] = useState(false)

  const load = useCallback(async () => {
    setLoading(true)
    try {
      const [news, events, sources, digest, status] = await Promise.all([
        api('/api/news?limit=100'),
        api('/api/events?limit=100'),
        api('/api/sources'),
        api('/api/digest/today').catch(() => null),
        api('/api/system/status').catch(() => null),
      ])
      setData({ news, events, sources, digest, status })
    } catch (error) {
      notify(error.message, 'error')
    } finally {
      setLoading(false)
    }
  }, [notify])

  useEffect(() => { load() }, [load])

  const triggerCollect = async () => {
    setCollecting(true)
    try {
      const res = await api('/api/collect/run', { method: 'POST' })
      notify(`采集完成：新增 ${res.inserted} 篇，跳过 ${res.skipped} 篇，失败源 ${res.failed_sources} 个`)
      await load()
    } catch (error) {
      notify(error.message, 'error')
    } finally {
      setCollecting(false)
    }
  }

  const enabledSources = data.sources.filter((source) => source.enabled).length
  const sys = data.status
  const dbOk = sys?.checks?.database === 'ok'
  const redisOk = sys?.checks?.redis === 'ok'
  const llmText = sys?.llm?.configured
    ? (sys.llm.dual_model ? `${sys.llm.model} + ${sys.llm.synthesis_model}` : sys.llm.model)
    : '未配置密钥'

  return (
    <div className="page-grid">
      <section className="welcome-panel">
        <div>
          <p className="eyebrow">{todayLabel()}</p>
          <h2>把重要的事，<em>先看清楚。</em></h2>
          <p className="lede">聚合全球信源，追踪事件脉络，把过去 24 小时的噪音整理成一份值得精读的早报。</p>
          <div className="welcome-actions">
            <button className="hero-button" disabled={collecting} onClick={triggerCollect}>
              <Download size={14} className={collecting ? 'spin' : ''} />
              {collecting ? '正在采集中…' : '立即采集新闻'}
            </button>
            <button className="hero-ghost" onClick={() => onNavigate('digest')}>
              <FileText size={14} /> 查看今日早报
            </button>
            <button className="hero-ghost" onClick={() => onAsk('')}>
              <MessageSquareText size={14} /> 情报问答
            </button>
          </div>
        </div>
        <div className="signal-orbit">
          <div className="orbit-core"><Sparkles size={25} /><span>LIVE</span></div>
          <div className="orbit-ring ring-one" />
          <div className="orbit-ring ring-two" />
        </div>
      </section>

      <section className="metric-grid">
        <Metric icon={<Newspaper />} label="近期新闻" value={loading ? '—' : data.news.length} note="已归档报道" />
        <Metric icon={<Radio />} label="活跃事件" value={loading ? '—' : data.events.length} note="跨源聚合" />
        <Metric icon={<Rss />} label="启用信源" value={loading ? '—' : enabledSources} note={`共 ${data.sources.length} 个来源`} />
        <Metric
          icon={<FileText />}
          label="早报状态"
          value={data.digest?.status === 'sent' ? '已发送' : data.digest ? '已生成' : '待生成'}
          note={data.digest?.digest_date || '今天'}
          tone={data.digest?.status === 'sent' ? 'green' : 'amber'}
        />
      </section>

      <section className="content-panel lead-panel">
        <PanelHeading icon={<BookOpen size={16} />} title="最新报道" action="查看全部" onAction={() => onNavigate('news')} />
        <div className="headline-list">
          {loading ? <Loading /> : data.news.length
            ? data.news.slice(0, 6).map((item, index) => <Headline key={item.id || index} item={item} index={index} />)
            : <Empty label="暂无报道，点击上方“立即采集新闻”开始抓取。" />}
        </div>
      </section>

      <section className="content-panel side-panel">
        <PanelHeading icon={<Activity size={16} />} title="系统运行状态" />
        <div className="status-list">
          <StatusRow
            label="基础设施"
            value={`PG: ${dbOk ? '正常' : '异常'} / Redis: ${redisOk ? '正常' : '异常'}`}
            state={sys ? (dbOk && redisOk ? '健康' : '异常') : '未知'}
            tone={dbOk && redisOk ? 'green' : 'amber'}
          />
          <StatusRow
            label="定时调度"
            value={sys ? `每 ${sys.scheduler.collection_interval_minutes} 分钟 · 早报 ${sys.scheduler.digest_schedule_time} (${sys.scheduler.digest_window_hours}h)` : '—'}
            state={sys?.scheduler?.running ? '运行中' : '未启用'}
            tone={sys?.scheduler?.running ? 'green' : 'amber'}
          />
          <StatusRow
            label="AI 模型"
            value={llmText}
            state={sys?.llm?.configured ? (sys.llm.dual_model ? '双模型' : '已连接') : '未配置'}
            tone={sys?.llm?.configured ? 'green' : 'amber'}
          />
          <StatusRow
            label="向量底座"
            value={sys?.embedding ? `${sys.embedding.model} (${sys.embedding.dim}d)` : '—'}
            state={sys?.embedding?.configured ? '已启用' : '词法模式'}
            tone={sys?.embedding?.configured ? 'green' : 'amber'}
          />
          <StatusRow
            label="推送渠道"
            value={sys?.delivery?.channel === 'wecom_group_bot' ? '企业微信群机器人' : (sys?.delivery?.channel || '—')}
            state={sys?.delivery?.configured ? '已就绪' : '未配置'}
            tone={sys?.delivery?.configured ? 'green' : 'amber'}
          />
        </div>

        {sys?.recent_tasks?.length > 0 && (
          <div className="task-log">
            <div className="task-log-title">最近任务记录</div>
            {sys.recent_tasks.slice(0, 5).map((task) => (
              <div className="task-log-row" key={task.id}>
                <span>{taskLabel(task.task_type)}</span>
                <span className={`task-badge ${task.status}`}>{task.status}</span>
                <small>{formatDate(task.finished_at || task.created_at)}</small>
              </div>
            ))}
          </div>
        )}

        <button className="text-action" onClick={load}><RefreshCw size={14} /> 刷新状态</button>
      </section>
    </div>
  )
}

function NewsView({ notify }) {
  const [items, setItems] = useState([])
  const [q, setQ] = useState('')
  const [category, setCategory] = useState('')
  const [loading, setLoading] = useState(true)

  const load = useCallback(async () => {
    setLoading(true)
    try {
      const qs = new URLSearchParams({ limit: '100' })
      if (q.trim()) qs.set('q', q.trim())
      if (category) qs.set('category', category)
      setItems(await api(`/api/news?${qs.toString()}`))
    } catch (error) {
      notify(error.message, 'error')
    } finally {
      setLoading(false)
    }
  }, [q, category, notify])

  useEffect(() => { load() }, [category])

  return (
    <div className="page-stack">
      <section className="toolbar">
        <div className="search-box">
          <span>⌕</span>
          <input
            value={q}
            onChange={(event) => setQ(event.target.value)}
            onKeyDown={(event) => event.key === 'Enter' && load()}
            placeholder="搜索标题或关键词"
          />
        </div>
        <select value={category} onChange={(event) => setCategory(event.target.value)}>
          <option value="">全部领域</option>
          {CATEGORIES.map((item) => <option key={item}>{item}</option>)}
        </select>
        <button className="primary-button" onClick={load}><RefreshCw size={15} />刷新</button>
      </section>
      <section className="content-panel table-panel">
        <div className="table-caption">
          <span>{loading ? '正在读取…' : `共 ${items.length} 条报道`}</span>
          <span className="caption-note">按发布时间倒序</span>
        </div>
        {loading ? <Loading /> : items.length ? (
          <div className="news-table">
            {items.map((item) => (
              <article className="news-row" key={item.id}>
                <div className="news-rank">{item.importance_score ? Math.round(item.importance_score) : '—'}</div>
                <div className="news-main">
                  <h3>{item.title}</h3>
                  <p>{item.summary || '暂无摘要'}</p>
                  <div className="row-meta">
                    <span><Tag size={12} />{item.category || '未分类'}</span>
                    <span><Clock3 size={12} />{formatDate(item.published_at)}</span>
                    <span>{item.source_name || '未知来源'}</span>
                  </div>
                </div>
                <a href={item.url} target="_blank" rel="noreferrer" className="external-link" title="打开原文">
                  <ArrowUpRight size={17} />
                </a>
              </article>
            ))}
          </div>
        ) : <Empty label="未找到匹配的新闻报道。" />}
      </section>
    </div>
  )
}

function EventsView({ notify, onAsk }) {
  const [items, setItems] = useState([])
  const [q, setQ] = useState('')
  const [category, setCategory] = useState('')
  const [expanded, setExpanded] = useState({})
  const [loading, setLoading] = useState(true)

  const load = useCallback(async () => {
    setLoading(true)
    try {
      const qs = new URLSearchParams({ limit: '100' })
      if (q.trim()) qs.set('q', q.trim())
      if (category) qs.set('category', category)
      setItems(await api(`/api/events?${qs.toString()}`))
    } catch (error) {
      notify(error.message, 'error')
    } finally {
      setLoading(false)
    }
  }, [q, category, notify])

  useEffect(() => { load() }, [category])

  const toggleExpand = (id) => setExpanded((prev) => ({ ...prev, [id]: !prev[id] }))

  return (
    <div className="page-stack">
      <section className="toolbar">
        <div className="search-box">
          <span>⌕</span>
          <input
            value={q}
            onChange={(event) => setQ(event.target.value)}
            onKeyDown={(event) => event.key === 'Enter' && load()}
            placeholder="搜索事件标题或摘要"
          />
        </div>
        <select value={category} onChange={(event) => setCategory(event.target.value)}>
          <option value="">全部领域</option>
          {CATEGORIES.map((item) => <option key={item}>{item}</option>)}
        </select>
        <button className="primary-button" onClick={load}><RefreshCw size={15} />刷新</button>
      </section>
      <section className="content-panel table-panel">
        <div className="table-caption">
          <span>{loading ? '正在读取…' : `${items.length} 个聚合事件`}</span>
          <span className="caption-note">按重要性排序 · 点击展开关联报道</span>
        </div>
        {loading ? <Loading /> : items.length ? (
          <div className="event-list">
            {items.map((item) => {
              const articles = Array.isArray(item.news_items) ? item.news_items : []
              const isOpen = !!expanded[item.id]
              return (
                <article className="event-row" key={item.id}>
                  <div className="event-score">{Math.round(item.importance_score || 0)}<small>分</small></div>
                  <div className="event-body">
                    <div className="event-header" onClick={() => toggleExpand(item.id)}>
                      <h3>{item.canonical_title}</h3>
                      {articles.length > 0 && (
                        <button type="button" className="expand-button" aria-label="展开来源报道">
                          {isOpen ? <ChevronDown size={15} /> : <ChevronRight size={15} />}
                        </button>
                      )}
                    </div>
                    <p>{item.briefing?.core_facts || item.summary || '跨来源报道已归并为同一事件。'}</p>
                    {(item.briefing?.why_it_matters || item.briefing?.source_perspectives || item.briefing?.historical_context) && (
                      <div className="briefing-notes">
                        {item.briefing.why_it_matters && (
                          <div><strong>影响研判：</strong>{item.briefing.why_it_matters}</div>
                        )}
                        {item.briefing.source_perspectives && (
                          <div><strong>多源视角：</strong>{item.briefing.source_perspectives}</div>
                        )}
                        {item.briefing.historical_context && (
                          <div><strong>脉络延续：</strong>{item.briefing.historical_context}</div>
                        )}
                      </div>
                    )}
                    <div className="row-meta">
                      <span><Tag size={12} />{item.category || '未分类'}</span>
                      <span>{articles.length} 篇来源报道</span>
                      <span><Clock3 size={12} />{formatDate(item.last_seen_at)}</span>
                      <button
                        type="button"
                        className="inline-ask-btn"
                        onClick={() => onAsk(`请基于新闻库梳理并分析「${item.canonical_title}」的最新进展、核心影响与历史脉络。`)}
                      >
                        <MessageSquareText size={12} />向 AI 追问
                      </button>
                    </div>
                    {isOpen && articles.length > 0 && (
                      <div className="event-articles">
                        {articles.map((article) => (
                          <a
                            key={article.id}
                            href={article.url}
                            target="_blank"
                            rel="noreferrer"
                            className="event-article-link"
                          >
                            <span className="article-source">{article.source_name || '未知来源'}</span>
                            <span className="article-title">{article.title}</span>
                            <ArrowUpRight size={13} />
                          </a>
                        ))}
                      </div>
                    )}
                  </div>
                </article>
              )
            })}
          </div>
        ) : <Empty label="暂无事件聚合数据" />}
      </section>
    </div>
  )
}

function DigestView({ notify, onAsk }) {
  const [history, setHistory] = useState([])
  const [selectedDate, setSelectedDate] = useState('')
  const [digest, setDigest] = useState(null)
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)

  const loadDigest = useCallback(async (dateStr) => {
    setLoading(true)
    try {
      const path = dateStr ? `/api/digest/${dateStr}` : '/api/digest/today'
      const result = await api(path)
      setDigest(result)
      if (!dateStr && result?.digest_date) setSelectedDate(result.digest_date)
    } catch (error) {
      setDigest({ error: error.message })
    } finally {
      setLoading(false)
    }
  }, [])

  const loadHistory = useCallback(async () => {
    try {
      const list = await api('/api/digest/history?limit=14')
      setHistory(list)
    } catch {
      setHistory([])
    }
  }, [])

  useEffect(() => {
    loadHistory()
    loadDigest('')
  }, [loadHistory, loadDigest])

  const selectDate = (dateStr) => {
    setSelectedDate(dateStr)
    loadDigest(dateStr)
  }

  const runAction = async (path, label) => {
    setBusy(true)
    try {
      await api(path, { method: 'POST' })
      notify(`${label}成功`)
      await loadHistory()
      await loadDigest(selectedDate)
    } catch (error) {
      notify(error.message, 'error')
    } finally {
      setBusy(false)
    }
  }

  const dateQuery = selectedDate ? `digest_date=${encodeURIComponent(selectedDate)}` : ''
  const generatePath = `/api/digest/generate${dateQuery ? `?${dateQuery}` : ''}`
  const forcePath = `/api/digest/generate?${dateQuery ? `${dateQuery}&` : ''}force=true`
  const sendPath = `/api/digest/send${dateQuery ? `?${dateQuery}` : ''}`
  const windowLabel = digest?.sections?.window?.label

  return (
    <div className="page-stack">
      <section className="digest-hero">
        <div>
          <p className="eyebrow">DAILY BRIEF / {selectedDate || todayLabel()}</p>
          <h2>今天的世界，<em>已经整理好。</em></h2>
          <p>覆盖 24 小时滚动新闻窗口，融合跨源聚合、全局 Top-3 与 AI 趋势洞察。</p>
        </div>
        <div className="digest-actions">
          <button className="primary-button" disabled={busy} onClick={() => runAction(generatePath, '早报生成')}>
            <Sparkles size={15} />生成早报
          </button>
          <button className="secondary-button" disabled={busy} onClick={() => runAction(forcePath, '强制重生成')}>
            <RotateCcw size={15} />强制重生成
          </button>
          <button className="secondary-button" disabled={busy} onClick={() => runAction(sendPath, '早报推送')}>
            <Send size={15} />推送企业微信
          </button>
          <button
            className="secondary-button"
            onClick={() => onAsk(`请结合 ${selectedDate || '今日'} 的早报内容，帮我重点拆解最值得关注的 3 个趋势和潜在影响。`)}
          >
            <MessageSquareText size={15} />追问早报
          </button>
        </div>
      </section>

      {history.length > 0 && (
        <section className="history-strip" aria-label="历史早报">
          <span className="history-label"><Calendar size={13} /> 历史归档</span>
          <div className="history-pills">
            {history.map((item) => (
              <button
                key={item.id}
                className={`history-pill ${selectedDate === item.digest_date ? 'active' : ''}`}
                onClick={() => selectDate(item.digest_date)}
              >
                {item.digest_date}
                <small className={item.status}>{item.status === 'sent' ? '已发' : item.status}</small>
              </button>
            ))}
          </div>
        </section>
      )}

      <section className="content-panel digest-panel">
        {loading ? <Loading /> : digest?.error ? (
          <Empty label="该日期还没有早报，点击上方“生成早报”即可生成。" />
        ) : (
          <>
            <div className="digest-meta">
              <span className={`status-pill ${digest.status}`}>{digest.status}</span>
              <span>{digest.digest_date}</span>
              {windowLabel && <span>覆盖：{windowLabel}</span>}
              <span>{digest.timezone}</span>
            </div>
            <pre className="digest-content">{digest.content || '早报内容为空。'}</pre>
          </>
        )}
      </section>
    </div>
  )
}

const EMPTY_SOURCE_FORM = { name: '', url: '', category: 'AI', language: 'en', priority: 50 }

function SourcesView({ notify }) {
  const [sources, setSources] = useState([])
  const [loading, setLoading] = useState(true)
  const [form, setForm] = useState(EMPTY_SOURCE_FORM)
  const [editingId, setEditingId] = useState(null)
  const [testingId, setTestingId] = useState(null)
  const [testResults, setTestResults] = useState({})

  const load = useCallback(async () => {
    setLoading(true)
    try {
      setSources(await api('/api/sources'))
    } catch (error) {
      notify(error.message, 'error')
    } finally {
      setLoading(false)
    }
  }, [notify])

  useEffect(() => { load() }, [load])

  const submitForm = async (event) => {
    event.preventDefault()
    try {
      const payload = {
        name: form.name.trim(),
        url: form.url.trim(),
        category: form.category,
        language: form.language,
        priority: Number(form.priority) || 0,
      }
      if (editingId) {
        await api(`/api/sources/${editingId}`, {
          method: 'PUT',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload),
        })
        notify('新闻源已更新')
      } else {
        await api('/api/sources', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ ...payload, source_type: 'rss' }),
        })
        notify('新闻源已添加')
      }
      setForm(EMPTY_SOURCE_FORM)
      setEditingId(null)
      await load()
    } catch (error) {
      notify(error.message, 'error')
    }
  }

  const startEdit = (source) => {
    setEditingId(source.id)
    setForm({
      name: source.name,
      url: source.url,
      category: source.category,
      language: source.language || 'en',
      priority: source.priority ?? 50,
    })
  }

  const cancelEdit = () => {
    setEditingId(null)
    setForm(EMPTY_SOURCE_FORM)
  }

  const toggle = async (source) => {
    try {
      await api(`/api/sources/${source.id}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ enabled: !source.enabled }),
      })
      await load()
    } catch (error) {
      notify(error.message, 'error')
    }
  }

  const removeSource = async (source) => {
    if (!window.confirm(`确认删除新闻源“${source.name}”及其关联文章吗？`)) return
    try {
      await api(`/api/sources/${source.id}`, { method: 'DELETE' })
      if (editingId === source.id) cancelEdit()
      notify('新闻源已删除')
      await load()
    } catch (error) {
      notify(error.message, 'error')
    }
  }

  const testSource = async (source) => {
    setTestingId(source.id)
    try {
      const res = await api(`/api/sources/${source.id}/test`, { method: 'POST' })
      setTestResults((prev) => ({ ...prev, [source.id]: res }))
      if (res.ok) notify(`测试成功：${source.name} 返回 ${res.items_count} 篇 (${res.latency_ms}ms)`)
      else notify(`测试失败：${res.error}`, 'error')
    } catch (error) {
      notify(error.message, 'error')
    } finally {
      setTestingId(null)
    }
  }

  return (
    <div className="source-layout">
      <section className="content-panel table-panel">
        <div className="table-caption">
          <span>{loading ? '正在读取…' : `${sources.length} 个新闻源`}</span>
          <span className="caption-note">优先级越高越先采集</span>
        </div>
        {loading ? <Loading /> : sources.map((source) => {
          const test = testResults[source.id]
          return (
            <div className="source-row-wrap" key={source.id}>
              <div className="source-row">
                <div className={`source-icon ${source.enabled ? 'enabled' : ''}`}><Rss size={16} /></div>
                <div className="source-copy">
                  <strong>
                    {source.name}
                    <em className="source-lang">{source.language || 'en'} · P{source.priority}</em>
                  </strong>
                  <span>{source.url}</span>
                </div>
                <span className="source-category">{source.category}</span>
                <div className="source-actions">
                  <button
                    className="mini-action"
                    title="测试抓取"
                    disabled={testingId === source.id}
                    onClick={() => testSource(source)}
                  >
                    <FlaskConical size={13} className={testingId === source.id ? 'spin' : ''} />
                  </button>
                  <button className="mini-action" title="编辑" onClick={() => startEdit(source)}>
                    <Pencil size={13} />
                  </button>
                  <button className="mini-action danger" title="删除" onClick={() => removeSource(source)}>
                    <Trash2 size={13} />
                  </button>
                  <button
                    className={`switch ${source.enabled ? 'on' : ''}`}
                    onClick={() => toggle(source)}
                    aria-label={`切换 ${source.name}`}
                  >
                    <span />
                  </button>
                </div>
              </div>
              {test && (
                <div className={`source-test-banner ${test.ok ? 'ok' : 'fail'}`}>
                  {test.ok
                    ? `✓ 解析成功：${test.items_count} 条，耗时 ${test.latency_ms}ms${test.sample_titles?.[0] ? ` · 示例：${test.sample_titles[0]}` : ''}`
                    : `✕ 抓取失败 (${test.latency_ms}ms)：${test.error}`}
                </div>
              )}
            </div>
          )
        })}
      </section>

      <section className="content-panel add-source">
        <div className="panel-title">
          <Rss size={16} />
          {editingId ? '编辑新闻源' : '添加新闻源'}
        </div>
        <form onSubmit={submitForm}>
          <label>
            名称
            <input
              required
              value={form.name}
              onChange={(e) => setForm({ ...form, name: e.target.value })}
              placeholder="例如：MIT Technology Review"
            />
          </label>
          <label>
            RSS 地址
            <input
              required
              type="url"
              value={form.url}
              onChange={(e) => setForm({ ...form, url: e.target.value })}
              placeholder="https://…"
            />
          </label>
          <div className="form-row-2">
            <label>
              领域
              <select value={form.category} onChange={(e) => setForm({ ...form, category: e.target.value })}>
                {CATEGORIES.map((item) => <option key={item}>{item}</option>)}
              </select>
            </label>
            <label>
              语言
              <select value={form.language} onChange={(e) => setForm({ ...form, language: e.target.value })}>
                <option value="en">英文 (en)</option>
                <option value="zh">中文 (zh)</option>
              </select>
            </label>
          </div>
          <label>
            优先级（0–1000）
            <input
              type="number"
              min={0}
              max={1000}
              value={form.priority}
              onChange={(e) => setForm({ ...form, priority: e.target.value })}
            />
          </label>
          <div className="form-buttons">
            <button className="primary-button" type="submit">
              <Rss size={15} /> {editingId ? '保存修改' : '保存新闻源'}
            </button>
            {editingId && (
              <button className="secondary-button" type="button" onClick={cancelEdit}>
                取消
              </button>
            )}
          </div>
        </form>
      </section>
    </div>
  )
}

function PreferencesView({ notify }) {
  const [focusText, setFocusText] = useState('')
  const [mutedText, setMutedText] = useState('')
  const [boost, setBoost] = useState(12)
  const [quotas, setQuotas] = useState(() => Object.fromEntries(CATEGORIES.map((c) => [c, 3])))
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)

  const load = useCallback(async () => {
    setLoading(true)
    try {
      const pref = await api('/api/preferences')
      setFocusText((pref.focus_keywords || []).join(', '))
      setMutedText((pref.muted_keywords || []).join(', '))
      setBoost(pref.keyword_boost ?? 12)
      setQuotas(Object.fromEntries(CATEGORIES.map((c) => [c, pref.category_quotas?.[c] ?? 3])))
    } catch (error) {
      notify(error.message, 'error')
    } finally {
      setLoading(false)
    }
  }, [notify])

  useEffect(() => { load() }, [load])

  const parseKeywords = (raw) =>
    raw.split(/[,，\n]/).map((s) => s.trim()).filter(Boolean)

  const save = async (event) => {
    event.preventDefault()
    setSaving(true)
    try {
      await api('/api/preferences', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          focus_keywords: parseKeywords(focusText),
          muted_keywords: parseKeywords(mutedText),
          keyword_boost: Number(boost) || 0,
          category_quotas: Object.fromEntries(
            CATEGORIES.map((c) => [c, Math.max(0, Math.min(10, Number(quotas[c]) || 0))])
          ),
        }),
      })
      notify('个人偏好已保存，将在下次早报生成时生效')
    } catch (error) {
      notify(error.message, 'error')
    } finally {
      setSaving(false)
    }
  }

  return (
    <div className="page-stack">
      <section className="content-panel pref-panel">
        <div className="panel-title"><SlidersHorizontal size={16} /> 个人早报选材与权重偏好</div>
        {loading ? <Loading /> : (
          <form className="pref-form" onSubmit={save}>
            <label>
              关注关键词（逗号或换行分隔，命中时提升早报排序权重）
              <textarea
                rows={3}
                value={focusText}
                onChange={(e) => setFocusText(e.target.value)}
                placeholder="例如：DeepSeek, Agent, Rust, 半导体, OpenAI"
              />
            </label>
            <label>
              屏蔽关键词（逗号或换行分隔，命中时自动从早报过滤）
              <textarea
                rows={3}
                value={mutedText}
                onChange={(e) => setMutedText(e.target.value)}
                placeholder="例如：八卦, 抽奖, 广告"
              />
            </label>
            <label>
              关注词命中加分（0–50，默认 12）
              <input
                type="number"
                min={0}
                max={50}
                step={1}
                value={boost}
                onChange={(e) => setBoost(e.target.value)}
              />
            </label>
            <div className="quota-section">
              <span>各领域早报条数配额（0 表示隐藏该领域，最多 10 条）</span>
              <div className="quota-grid">
                {CATEGORIES.map((cat) => (
                  <label key={cat} className="quota-item">
                    <span>{cat}</span>
                    <input
                      type="number"
                      min={0}
                      max={10}
                      value={quotas[cat] ?? 3}
                      onChange={(e) => setQuotas((prev) => ({ ...prev, [cat]: e.target.value }))}
                    />
                  </label>
                ))}
              </div>
            </div>
            <div>
              <button className="primary-button" type="submit" disabled={saving}>
                <Check size={15} /> {saving ? '保存中…' : '保存个人偏好'}
              </button>
            </div>
          </form>
        )}
      </section>
    </div>
  )
}

function KeyModal({ value, authError, onSave, onClose }) {
  const [draft, setDraft] = useState(value)
  return (
    <div className="modal-backdrop">
      <div className="modal">
        <button className="modal-close" onClick={onClose} title="关闭"><X size={17} /></button>
        <div className="modal-icon"><ShieldCheck size={20} /></div>
        <p className="eyebrow">ADMIN ACCESS</p>
        <h2>输入管理密钥</h2>
        <p>
          {authError
            ? '当前密钥未填写或校验失败（401），请粘贴正确的 ADMIN_API_KEY。'
            : '密钥将保存在当前浏览器本地存储中，下次打开自动登录（清空保存即可退出）。'}
        </p>
        <input
          autoFocus
          type="password"
          value={draft}
          onChange={(event) => setDraft(event.target.value)}
          onKeyDown={(event) => event.key === 'Enter' && onSave(draft)}
          placeholder="请输入 ADMIN_API_KEY"
        />
        <div className="form-buttons">
          <button className="primary-button full" onClick={() => onSave(draft)}>
            <LogIn size={15} />保存并进入编辑台
          </button>
          {value && (
            <button className="secondary-button" type="button" onClick={() => onSave('')}>
              清除密钥
            </button>
          )}
        </div>
      </div>
    </div>
  )
}

function createSessionKey() {
  return `web-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`
}

const STARTER_PROMPTS = [
  {
    tag: '今日早报',
    text: '今天早报里最值得关注的 3 件事是什么？各自有什么影响？',
  },
  {
    tag: '语义检索',
    text: '最近 AI 安全与模型发布领域有哪些重要进展？',
  },
  {
    tag: '事件脉络',
    text: '帮我梳理近期芯片出口管制或科技监管相关的事件时间线。',
  },
  {
    tag: '商业财经',
    text: '最近有哪些值得留意的科技并购、消费或财经风险信号？',
  },
]

const TOOL_LABELS = {
  semantic_search_news: '语义检索',
  search_news: '关键词搜索',
  get_latest_news: '最新新闻',
  get_news_by_category: '领域新闻',
  get_news_detail: '正文详情',
  search_events: '事件检索',
  get_event_timeline: '事件时间线',
  get_daily_digest: '读取早报',
  analyze_news: '深度分析',
  summarize_news: '单篇摘要',
}

function formatToolCallBadge(call) {
  const fn = call?.function || {}
  const name = fn.name || ''
  const label = TOOL_LABELS[name] || name || '工具检索'
  let args = fn.arguments
  if (typeof args === 'string') {
    try { args = JSON.parse(args) } catch { args = {} }
  }
  const detail = args?.query || args?.category || args?.digest_date || ''
  return detail ? `${label} · ${String(detail).slice(0, 24)}` : label
}

function renderInlineMarkdown(text) {
  const tokens = []
  const pattern = /(\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)|\*\*([^*]+)\*\*|`([^`]+)`|(https?:\/\/[^\s<>"')\]]+))/g
  let lastIndex = 0
  let match
  let key = 0
  while ((match = pattern.exec(text)) !== null) {
    if (match.index > lastIndex) {
      tokens.push(text.slice(lastIndex, match.index))
    }
    if (match[2] && match[3]) {
      tokens.push(
        <a key={key++} href={match[3]} target="_blank" rel="noreferrer" className="md-link">
          {match[2]}<ArrowUpRight size={11} />
        </a>
      )
    } else if (match[4]) {
      tokens.push(<strong key={key++}>{match[4]}</strong>)
    } else if (match[5]) {
      tokens.push(<code key={key++} className="md-code">{match[5]}</code>)
    } else if (match[6]) {
      tokens.push(
        <a key={key++} href={match[6]} target="_blank" rel="noreferrer" className="md-link">
          原文链接<ArrowUpRight size={11} />
        </a>
      )
    }
    lastIndex = pattern.lastIndex
  }
  if (lastIndex < text.length) {
    tokens.push(text.slice(lastIndex))
  }
  return tokens
}

function SimpleMarkdown({ text }) {
  const lines = String(text || '').replace(/\r\n/g, '\n').split('\n')
  const blocks = []
  let i = 0
  let key = 0

  while (i < lines.length) {
    const raw = lines[i]
    const trimmed = raw.trim()
    if (!trimmed) {
      i += 1
      continue
    }
    if (/^#{1,4}\s+/.test(trimmed)) {
      const heading = trimmed.replace(/^#{1,4}\s+/, '')
      blocks.push(<h4 key={key++} className="md-heading">{renderInlineMarkdown(heading)}</h4>)
      i += 1
      continue
    }
    if (/^>\s?/.test(trimmed)) {
      const quoteLines = []
      while (i < lines.length && /^>\s?/.test(lines[i].trim())) {
        quoteLines.push(lines[i].trim().replace(/^>\s?/, ''))
        i += 1
      }
      blocks.push(
        <blockquote key={key++} className="md-quote">
          {quoteLines.map((line, idx) => <p key={idx}>{renderInlineMarkdown(line)}</p>)}
        </blockquote>
      )
      continue
    }
    if (/^[-*•]\s+/.test(trimmed)) {
      const items = []
      while (i < lines.length && /^[-*•]\s+/.test(lines[i].trim())) {
        items.push(lines[i].trim().replace(/^[-*•]\s+/, ''))
        i += 1
      }
      blocks.push(
        <ul key={key++} className="md-list">
          {items.map((item, idx) => <li key={idx}>{renderInlineMarkdown(item)}</li>)}
        </ul>
      )
      continue
    }
    if (/^\d+[.)、]\s+/.test(trimmed)) {
      const items = []
      while (i < lines.length && /^\d+[.)、]\s+/.test(lines[i].trim())) {
        items.push(lines[i].trim().replace(/^\d+[.)、]\s+/, ''))
        i += 1
      }
      blocks.push(
        <ol key={key++} className="md-list ordered">
          {items.map((item, idx) => <li key={idx}>{renderInlineMarkdown(item)}</li>)}
        </ol>
      )
      continue
    }
    const paraLines = []
    while (
      i < lines.length
      && lines[i].trim()
      && !/^#{1,4}\s+/.test(lines[i].trim())
      && !/^>\s?/.test(lines[i].trim())
      && !/^[-*•]\s+/.test(lines[i].trim())
      && !/^\d+[.)、]\s+/.test(lines[i].trim())
    ) {
      paraLines.push(lines[i].trim())
      i += 1
    }
    blocks.push(
      <p key={key++} className="md-para">
        {paraLines.map((line, idx) => (
          <React.Fragment key={idx}>
            {idx > 0 && <br />}
            {renderInlineMarkdown(line)}
          </React.Fragment>
        ))}
      </p>
    )
  }

  return <div className="md-body">{blocks}</div>
}

function AskView({ notify, seed, onConsumeSeed }) {
  const [conversations, setConversations] = useState([])
  const [loadingList, setLoadingList] = useState(true)
  const [sessionKey, setSessionKey] = useState(() => createSessionKey())
  const [messages, setMessages] = useState([])
  const [loadingThread, setLoadingThread] = useState(false)
  const [input, setInput] = useState('')
  const [sending, setSending] = useState(false)
  const [sysStatus, setSysStatus] = useState(null)
  const [showMobileHistory, setShowMobileHistory] = useState(false)
  const threadEndRef = useRef(null)
  const inputRef = useRef(null)

  const loadConversations = useCallback(async () => {
    setLoadingList(true)
    try {
      const [list, status] = await Promise.all([
        api('/api/agent/conversations?limit=30'),
        api('/api/system/status').catch(() => null),
      ])
      setConversations(list)
      if (status) setSysStatus(status)
    } catch (error) {
      notify(error.message, 'error')
    } finally {
      setLoadingList(false)
    }
  }, [notify])

  useEffect(() => { loadConversations() }, [loadConversations])

  useEffect(() => {
    if (seed?.prompt) {
      setSessionKey(createSessionKey())
      setMessages([])
      setInput(seed.prompt)
      onConsumeSeed?.()
      window.setTimeout(() => inputRef.current?.focus(), 40)
    }
  }, [seed, onConsumeSeed])

  useEffect(() => {
    threadEndRef.current?.scrollIntoView({ behavior: 'smooth', block: 'end' })
  }, [messages, sending])

  const openConversation = async (key) => {
    if (sending) return
    setSessionKey(key)
    setShowMobileHistory(false)
    setLoadingThread(true)
    try {
      const detail = await api(`/api/agent/conversations/${encodeURIComponent(key)}`)
      setMessages(detail.messages || [])
    } catch (error) {
      notify(error.message, 'error')
    } finally {
      setLoadingThread(false)
    }
  }

  const startNewChat = () => {
    if (sending) return
    setSessionKey(createSessionKey())
    setMessages([])
    setShowMobileHistory(false)
    window.setTimeout(() => inputRef.current?.focus(), 40)
  }

  const removeConversation = async (event, key) => {
    event.stopPropagation()
    if (sending) return
    try {
      await api(`/api/agent/conversations/${encodeURIComponent(key)}`, { method: 'DELETE' })
      setConversations((prev) => prev.filter((item) => item.session_key !== key))
      if (sessionKey === key) {
        setSessionKey(createSessionKey())
        setMessages([])
      }
      notify('已删除该会话')
    } catch (error) {
      notify(error.message, 'error')
    }
  }

  const sendMessage = async (rawText) => {
    const text = (rawText ?? input).trim()
    if (!text || sending) return
    const activeKey = sessionKey
    const tempUserId = `u-${Date.now()}`
    setInput('')
    setSending(true)
    setMessages((prev) => [
      ...prev,
      { id: tempUserId, role: 'user', content: text, tool_calls: [], sources: [], created_at: new Date().toISOString() },
    ])
    try {
      const res = await api('/api/agent/chat', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ message: text, session_key: activeKey }),
      })
      setMessages((prev) => [
        ...prev,
        {
          id: `a-${Date.now()}`,
          role: 'assistant',
          content: res.content,
          tool_calls: res.tool_calls || [],
          sources: res.sources || [],
          created_at: new Date().toISOString(),
        },
      ])
      const list = await api('/api/agent/conversations?limit=30').catch(() => null)
      if (list) setConversations(list)
    } catch (error) {
      notify(error.message, 'error')
      setMessages((prev) => [
        ...prev,
        {
          id: `err-${Date.now()}`,
          role: 'assistant',
          content: `请求未完成：${error.message}`,
          tool_calls: [],
          sources: [],
          isError: true,
          created_at: new Date().toISOString(),
        },
      ])
    } finally {
      setSending(false)
      window.setTimeout(() => inputRef.current?.focus(), 40)
    }
  }

  const handleKeyDown = (event) => {
    if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent?.isComposing) {
      event.preventDefault()
      sendMessage()
    }
  }

  const ragReady = !!sysStatus?.embedding?.configured
  const modelName = sysStatus?.llm?.model || 'deepseek-chat'

  return (
    <div className="ask-layout">
      <aside className={`content-panel ask-sidebar ${showMobileHistory ? 'mobile-open' : ''}`}>
        <div className="ask-sidebar-head">
          <button type="button" className="primary-button full" disabled={sending} onClick={startNewChat}>
            <Plus size={15} />新建对话
          </button>
        </div>
        <div className="ask-conv-list">
          {loadingList ? (
            <div className="ask-list-note"><RefreshCw size={13} className="spin" />读取会话…</div>
          ) : conversations.length ? (
            conversations.map((conv) => (
              <div
                key={conv.session_key}
                role="button"
                tabIndex={0}
                className={`ask-conv-item ${conv.session_key === sessionKey ? 'active' : ''}`}
                onClick={() => openConversation(conv.session_key)}
                onKeyDown={(e) => e.key === 'Enter' && openConversation(conv.session_key)}
              >
                <div className="ask-conv-copy">
                  <strong>{conv.title}</strong>
                  <small>{conv.message_count} 条 · {formatDate(conv.updated_at || conv.created_at)}</small>
                </div>
                <button
                  type="button"
                  className="ask-conv-del"
                  title="删除会话"
                  aria-label="删除会话"
                  onClick={(e) => removeConversation(e, conv.session_key)}
                >
                  <Trash2 size={13} />
                </button>
              </div>
            ))
          ) : (
            <div className="ask-list-note">暂无历史会话，直接向右提问即可自动保存。</div>
          )}
        </div>
      </aside>

      <section className="content-panel ask-stage">
        <header className="ask-stage-bar">
          <div className="ask-stage-status">
            <span className={`rag-pill ${ragReady ? 'ready' : ''}`}>
              <Search size={12} />
              {ragReady ? `RAG 向量检索已就绪 (${sysStatus.embedding.model})` : '关键词检索模式'}
            </span>
            <span className="model-pill">{modelName}</span>
          </div>
          <div className="ask-stage-actions">
            <button
              type="button"
              className="secondary-button mobile-history-toggle"
              onClick={() => setShowMobileHistory((v) => !v)}
            >
              <Clock3 size={14} />历史 ({conversations.length})
            </button>
            <button type="button" className="secondary-button" disabled={sending} onClick={startNewChat}>
              <Plus size={14} />新会话
            </button>
          </div>
        </header>

        <div className="ask-thread">
          {loadingThread ? (
            <Loading />
          ) : messages.length === 0 ? (
            <div className="ask-welcome">
              <p className="eyebrow">NEWSROOM INTELLIGENCE Q&amp;A</p>
              <h2>直接向你的新闻库提问</h2>
              <p className="ask-welcome-sub">
                回答严格基于已采集的新闻、聚类事件与每日早报，自动调用语义检索与 30 天事件时间线，并附上可溯源的原文链接。
              </p>
              <div className="starter-grid">
                {STARTER_PROMPTS.map((item) => (
                  <button
                    key={item.text}
                    type="button"
                    className="starter-card"
                    disabled={sending}
                    onClick={() => sendMessage(item.text)}
                  >
                    <span className="starter-tag">{item.tag}</span>
                    <strong>{item.text}</strong>
                  </button>
                ))}
              </div>
            </div>
          ) : (
            <div className="ask-messages">
              {messages.map((msg) => (
                <article
                  key={msg.id}
                  className={`ask-msg ${msg.role === 'user' ? 'user' : 'assistant'} ${msg.isError ? 'is-error' : ''}`}
                >
                  {msg.role === 'user' ? (
                    <div className="user-bubble">{msg.content}</div>
                  ) : (
                    <div className="assistant-card">
                      <div className="assistant-head">
                        <span className="assistant-label"><Sparkles size={13} />情报助手</span>
                        {msg.tool_calls?.length > 0 && (
                          <div className="tool-trace-bar">
                            {msg.tool_calls.map((call, idx) => (
                              <span key={call.id || idx} className="tool-chip">
                                <Search size={11} />{formatToolCallBadge(call)}
                              </span>
                            ))}
                          </div>
                        )}
                      </div>
                      <SimpleMarkdown text={msg.content} />
                      {msg.sources?.length > 0 && (
                        <div className="source-chips">
                          <span className="source-chips-label">参考信源</span>
                          <div className="source-chip-list">
                            {msg.sources.map((src, idx) => (
                              <a
                                key={src.url || idx}
                                href={src.url}
                                target="_blank"
                                rel="noreferrer"
                                className="source-chip"
                              >
                                {src.source_name && <em>{src.source_name}</em>}
                                <span>{src.title}</span>
                                <ArrowUpRight size={12} />
                              </a>
                            ))}
                          </div>
                        </div>
                      )}
                    </div>
                  )}
                </article>
              ))}
              {sending && (
                <article className="ask-msg assistant">
                  <div className="assistant-card thinking">
                    <RefreshCw size={14} className="spin" />
                    <span>正在检索新闻与事件库并生成回答…</span>
                  </div>
                </article>
              )}
              <div ref={threadEndRef} />
            </div>
          )}
        </div>

        <form
          className="ask-composer"
          onSubmit={(event) => {
            event.preventDefault()
            sendMessage()
          }}
        >
          <textarea
            ref={inputRef}
            rows={2}
            value={input}
            onChange={(event) => setInput(event.target.value)}
            onKeyDown={handleKeyDown}
            disabled={sending}
            placeholder="输入想查的新闻、事件脉络或早报问题…（Enter 发送，Shift+Enter 换行）"
            maxLength={4000}
          />
          <div className="ask-composer-foot">
            <small>{input.length} / 4000</small>
            <button type="submit" className="primary-button" disabled={sending || !input.trim()}>
              {sending ? <RefreshCw size={14} className="spin" /> : <Send size={14} />}
              {sending ? '思考中…' : '发送提问'}
            </button>
          </div>
        </form>
      </section>
    </div>
  )
}

function Metric({ icon, label, value, note, tone = 'blue' }) {
  return (
    <div className={`metric-card ${tone}`}>
      <div className="metric-icon">{icon}</div>
      <div>
        <span>{label}</span>
        <strong>{value}</strong>
        <small>{note}</small>
      </div>
    </div>
  )
}

function PanelHeading({ icon, title, action, onAction }) {
  return (
    <div className="panel-heading">
      <div>{icon}<h2>{title}</h2></div>
      {action && (
        <button className="link-button" onClick={onAction}>
          {action}<ArrowUpRight size={14} />
        </button>
      )}
    </div>
  )
}

function Headline({ item, index }) {
  return (
    <article className="headline">
      <span className="headline-index">0{index + 1}</span>
      <div>
        <h3>{item.title}</h3>
        <p>{item.summary || '暂无摘要'}</p>
        <div className="row-meta">
          <span>{item.category || '未分类'}</span>
          <span>{formatDate(item.published_at)}</span>
        </div>
      </div>
    </article>
  )
}

function StatusRow({ label, value, state, tone = 'green' }) {
  return (
    <div className="status-row">
      <div>
        <strong>{label}</strong>
        <span>{value}</span>
      </div>
      <span className={`status-text ${tone}`}><i />{state}</span>
    </div>
  )
}

function taskLabel(type) {
  return { collect_news: 'RSS 采集', generate_daily_digest: '早报生成' }[type] || type
}

function Loading() {
  return <div className="loading"><RefreshCw size={16} className="spin" />正在读取数据…</div>
}

function Empty({ label }) {
  return <div className="empty"><BookOpen size={20} /><span>{label}</span></div>
}

function todayLabel() {
  return new Intl.DateTimeFormat('zh-CN', { dateStyle: 'full' }).format(new Date())
}

function formatDate(value) {
  if (!value) return '时间未知'
  return new Intl.DateTimeFormat('zh-CN', { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' }).format(new Date(value))
}

createRoot(document.getElementById('root')).render(<App />)
