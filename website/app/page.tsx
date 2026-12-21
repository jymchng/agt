import Link from "next/link";
import { CopyButton, SiteHeader } from "./components";

const repo = "https://github.com/jymchng/agt";

const navLinks = [
  { href: "#runtime", label: "Runtime" },
  { href: "#features", label: "Features" },
  { href: "#quickstart", label: "Quickstart" },
  { href: "/docs/", label: "Docs" },
];

function Mark({ size = 26 }: { size?: number }) {
  // The client's own mark, kept in its own colours.
  return <img src="/brand/agt-mark.svg" width={size} height={size} alt="" aria-hidden="true" />;
}

function Ticker() {
  return (
    <p className="hero__ticker" aria-hidden="true">
      <span>Python agent runtime ✻ Daemon-owned state ✻ Unix socket IPC ✻ Textual TUI ✻ SQLite durable ✻ Nested subagents ✻ Git worktrees ✻ Allow · deny · ask</span>
    </p>
  );
}

function HeroRibbon() {
  return (
    <svg className="hero__ribbon" viewBox="0 0 1280 420" preserveAspectRatio="xMidYMid slice" aria-hidden="true" focusable="false">
      <path className="ribbon__body" d="M -60 300 C 160 300 170 130 410 140 C 650 150 620 330 870 310 C 1090 292 1110 120 1350 160" />
      <path className="ribbon__light" d="M -60 272 C 160 272 170 102 410 112 C 650 122 620 302 870 282 C 1090 264 1110 92 1350 132" />
      <path className="ribbon__shade" d="M -60 332 C 160 332 170 162 410 172 C 650 182 620 362 870 342 C 1090 324 1110 152 1350 192" />
    </svg>
  );
}

function StatementRibbon() {
  return (
    <svg className="statement__ribbon" viewBox="0 0 620 320" aria-hidden="true" focusable="false">
      <path className="ribbon__body" d="M -20 250 C 110 110 250 330 400 180 C 490 90 560 70 640 150" />
      <path className="ribbon__light" d="M -20 226 C 110 86 250 306 400 156 C 490 66 560 46 640 126" />
      <path className="ribbon__shade" d="M -20 274 C 110 134 250 354 400 204 C 490 114 560 94 640 174" />
    </svg>
  );
}

function TerminalWindow() {
  return (
    <div className="term" data-ui role="img" aria-label="The agt terminal interface: a sessions list beside a running agent turn that is waiting for a shell permission.">
      <div className="term__bar">
        <span className="term__dots" aria-hidden="true"><i /><i /><i /></span>
        <span className="term__name"><Mark size={16} /> agt <span style={{ fontWeight: 500, fontFamily: "var(--font-mono)", fontSize: 11 }}>/ sessions</span></span>
        <span className="term__bar-right">
          <span className="term__chip term__chip--mint"><span className="pill__dot" />Daemon attached</span>
          <span className="term__chip term__chip--white">py 3.14.5</span>
          <span className="term__chip term__chip--sun">2 clients</span>
        </span>
      </div>
      <div className="term__body">
        <aside className="term__rail">
          <b className="is-on">Sessions <span>4</span></b>
          <b>Agents <span>7</span></b>
          <b>Tasks <span>3</span></b>
          <b>Approvals <span>1</span></b>
          <b>Activity</b>
          <b>Workspace</b>
          <b>Settings</b>
          <small>State owner<br /><strong>agt daemon</strong><br />unix socket · v1</small>
        </aside>
        <div className="term__list">
          <div className="term__list-head"><span>Sessions</span><span>4 attached</span></div>
          <div className="term__row">
            <i className="term__avatar" style={{ background: "var(--lavender)" }}>ar</i>
            <span><b>auth-refresh</b><small>2 agents · main</small></span>
            <em className="term__state term__state--run">running</em>
          </div>
          <div className="term__row">
            <i className="term__avatar" style={{ background: "var(--sunburst)" }}>br</i>
            <span><b>broker-retry</b><small>1 agent · main</small></span>
            <em className="term__state term__state--ask">needs you</em>
          </div>
          <div className="term__row">
            <i className="term__avatar" style={{ background: "var(--mint)" }}>ws</i>
            <span><b>worktree-sweep</b><small>3 agents · feat/sweep</small></span>
            <em className="term__state term__state--run">running</em>
          </div>
          <div className="term__row">
            <i className="term__avatar" style={{ background: "var(--sky)" }}>dp</i>
            <span><b>docs-pass</b><small>1 agent · main</small></span>
            <em className="term__state term__state--done">done</em>
          </div>
        </div>
        <div className="term__turn">
          <div className="term__turn-head">
            <Mark size={15} />
            <b>broker-retry</b>
            <small>turn 08</small>
            <em className="term__state term__state--run">running</em>
          </div>
          <div className="term__chat">
            <p className="term__prompt"><i>❯</i> Trace the retry path in broker/ and explain when a message is dead-lettered.</p>
            <p className="term__tool"><i>⎿</i> Read broker/retry.py · broker/queue.py</p>
            <p className="term__answer">Retries follow the queue&apos;s visibility timeout. When max_retries is spent, the broker moves the message to its dead-letter queue.</p>
            <p className="term__tool"><i>⎿</i> Subagent · explore · reading broker/tests</p>
            <div className="term__perm">
              <span>shell · pending approval</span>
              <b>Allow</b><b>Deny</b>
            </div>
          </div>
          <div className="term__composer">Message this session <span>↵</span></div>
        </div>
      </div>
    </div>
  );
}

function ArchDiagram() {
  return (
    <div className="arch" data-diagram role="img" aria-label="Clients connect over a versioned Unix socket to the agt daemon, which owns sessions, the broker, permissions, workspaces and events, writes them to SQLite and supervises agent processes.">
      <div className="arch__clients">
        <div className="arch__node arch__node--white">TUI clients<small>textual · 0..n</small></div>
        <div className="arch__node arch__node--white">CLI<small>same protocol</small></div>
        <div className="arch__node arch__node--white">Agent SDK<small>python · or any language</small></div>
      </div>
      <div className="arch__wire"><span>versioned NDJSON · Unix domain socket</span></div>
      <div className="arch__daemon">
        <svg className="arch__glyph" viewBox="0 0 48 48" aria-hidden="true" focusable="false">
          <path d="M24 3 45 24 24 45 3 24Z" fill="#ffffff" stroke="#000" strokeWidth="2" strokeLinejoin="round" />
          <path d="M24 16v8M17 24h14M17 24v6M31 24v6" fill="none" stroke="#000" strokeWidth="2.4" strokeLinecap="round" />
          <circle cx="24" cy="14" r="3" fill="#000" /><circle cx="17" cy="32" r="3" fill="#000" /><circle cx="31" cy="32" r="3" fill="#000" />
        </svg>
        <strong>agt daemon</strong>
        <div className="arch__parts">
          <span>Sessions</span><span>Broker</span><span>Permissions</span><span>Workspaces</span><span>Events</span>
        </div>
      </div>
      <svg className="arch__branch" viewBox="0 0 1000 30" preserveAspectRatio="none" aria-hidden="true" focusable="false">
        <path d="M500 0v12M500 12H250v12M500 12h250v12M250 24l-5 5 5 5 5-5M750 24l-5 5 5 5 5-5" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinejoin="round" />
      </svg>
      <div className="arch__down">
        <div className="arch__node arch__node--sun">SQLite · WAL<small>durable state · event history</small></div>
        <div className="arch__node arch__node--mint">Agent processes<small>supervised · isolated worktrees</small></div>
      </div>
      <div className="arch__legend">
        <span>Clients are disposable</span>
        <span>One versioned protocol</span>
        <span>State survives a disconnect</span>
      </div>
    </div>
  );
}

function FeatureIcon({ kind }: { kind: "sessions" | "subagents" | "broker" | "permissions" }) {
  if (kind === "sessions") {
    return (
      <svg viewBox="0 0 26 26" aria-hidden="true">
        <rect x="5" y="9" width="16" height="12" rx="3" fill="var(--sky)" stroke="var(--carbon)" strokeWidth="1.5" />
        <rect x="3" y="6" width="16" height="12" rx="3" fill="var(--lavender)" stroke="var(--carbon)" strokeWidth="1.5" />
        <path d="M8 11h8M8 14.5h5" stroke="var(--carbon)" strokeWidth="1.5" strokeLinecap="round" />
      </svg>
    );
  }
  if (kind === "subagents") {
    return (
      <svg viewBox="0 0 26 26" aria-hidden="true">
        <rect x="9" y="3" width="8" height="6" rx="2" fill="var(--mint)" stroke="var(--carbon)" strokeWidth="1.5" />
        <rect x="2" y="17" width="8" height="6" rx="2" fill="var(--sunburst)" stroke="var(--carbon)" strokeWidth="1.5" />
        <rect x="16" y="17" width="8" height="6" rx="2" fill="var(--lavender)" stroke="var(--carbon)" strokeWidth="1.5" />
        <path d="M13 9v4M13 13H6v4M13 13h7v4" fill="none" stroke="var(--carbon)" strokeWidth="1.5" strokeLinecap="round" />
      </svg>
    );
  }
  if (kind === "broker") {
    return (
      <svg viewBox="0 0 26 26" aria-hidden="true">
        <rect x="3" y="5" width="14" height="4" rx="2" fill="var(--sky)" stroke="var(--carbon)" strokeWidth="1.5" />
        <rect x="3" y="11" width="14" height="4" rx="2" fill="var(--lavender)" stroke="var(--carbon)" strokeWidth="1.5" />
        <rect x="3" y="17" width="14" height="4" rx="2" fill="var(--sunburst)" stroke="var(--carbon)" strokeWidth="1.5" />
        <circle cx="21" cy="19" r="3.5" fill="var(--mint)" stroke="var(--carbon)" strokeWidth="1.5" />
        <path d="m19.5 19 1.1 1.1 2-2.2" fill="none" stroke="var(--carbon)" strokeWidth="1.4" strokeLinecap="round" />
      </svg>
    );
  }
  return (
    <svg viewBox="0 0 26 26" aria-hidden="true">
      <path d="M13 3l9 4v6c0 5-3.8 8.4-9 10-5.2-1.6-9-5-9-10V7l9-4Z" fill="var(--mint)" stroke="var(--carbon)" strokeWidth="1.5" strokeLinejoin="round" />
      <circle cx="13" cy="12" r="2.5" fill="var(--paper)" stroke="var(--carbon)" strokeWidth="1.5" />
      <path d="M13 14.5V18" stroke="var(--carbon)" strokeWidth="1.5" strokeLinecap="round" />
    </svg>
  );
}

function FeatureStrip() {
  return (
    <svg className="features__strip" viewBox="0 0 1280 520" preserveAspectRatio="xMidYMid slice" role="img" aria-label="The agt daemon in the middle: TUI, CLI and SDK clients on the left; sessions, the broker, permissions and worktrees on the right.">
      <g transform="translate(0, 100)">
      <path d="M-40 250 C 200 80 400 320 640 170 C 880 20 1080 240 1320 90" fill="none" stroke="#4da2ff" strokeWidth="64" strokeLinecap="round" opacity="0.9" />
      <path d="M-40 226 C 200 56 400 296 640 146 C 880 -4 1080 216 1320 66" fill="none" stroke="#9ccbff" strokeWidth="18" strokeLinecap="round" />
      {[66, 136, 206].map((y) => (
        <g key={y}>
          <rect x="18" y={y - 26} width="168" height="52" rx="14" fill={y === 136 ? "#ffd731" : "#ffffff"} stroke="#000" strokeWidth="2" />
          <text x="34" y={y + 6} fontFamily="var(--font-ui)" fontSize="18" fontWeight="700" fill="#000">{y === 66 ? "TUI" : y === 136 ? "CLI" : "SDK"}</text>
          <circle cx="166" cy={y} r="5" fill="#000" />
          <path d={`M186 ${y}H340`} stroke="#000" strokeWidth="2" />
        </g>
      ))}
      <path d="M340 66v140M340 136h96" stroke="#000" strokeWidth="2" fill="none" />
      <path d="M430 130l8 6-8 6" fill="#000" />
      <rect x="440" y="64" width="300" height="144" rx="30" fill="#4da2ff" stroke="#000" strokeWidth="2" />
      <path d="M470 104 490 124 470 144 450 124Z" fill="#fff" stroke="#000" strokeWidth="2" strokeLinejoin="round" />
      <path d="M470 112v6M464 118h12M464 118v5M476 118v5" stroke="#000" strokeWidth="2" strokeLinecap="round" />
      <text x="510" y="130" fontFamily="var(--font-display)" fontSize="26" fontWeight="800" fill="#000">agt daemon</text>
      <text x="510" y="152" fontFamily="var(--font-mono)" fontSize="11" fill="#000">unix socket · v1</text>
      <path d="M740 136h72M812 136v-70M812 136v70M812 66h60M812 136h60M812 206h60" stroke="#000" strokeWidth="2" fill="none" />
      {[
        { y: 66, fill: "#ffd731", label: "sessions · sqlite" },
        { y: 136, fill: "#55db9c", label: "broker · mpmc" },
        { y: 206, fill: "#e9ccff", label: "permissions" },
      ].map((n) => (
        <g key={n.label}>
          <path d={`M866 ${n.y}l7 6-7 6`} fill="#000" />
          <rect x="880" y={n.y - 22} width="250" height="44" rx="12" fill={n.fill} stroke="#000" strokeWidth="2" />
          <text x="898" y={n.y + 5} fontFamily="var(--font-mono)" fontSize="13" fontWeight="700" fill="#000">{n.label}</text>
        </g>
      ))}
      <g>
        <rect x="880" y="242" width="250" height="44" rx="12" fill="#dceeff" stroke="#000" strokeWidth="2" />
        <text x="898" y="269" fontFamily="var(--font-mono)" fontSize="13" fontWeight="700" fill="#000">worktrees · git</text>
        <path d="M812 136v128h60" stroke="#000" strokeWidth="2" fill="none" /><path d="M866 258l7 6-7 6" fill="#000" />
      </g>
      <circle cx="1200" cy="70" r="22" fill="#fb4903" stroke="#000" strokeWidth="2" />
      <path d="M1200 56v28M1186 70h28M1190 60l20 20M1210 60l-20 20" stroke="#fff" strokeWidth="2" strokeLinecap="round" />
      </g>
      <rect x="60" y="30" width="150" height="46" rx="23" fill="#ffd731" stroke="#000" strokeWidth="2" />
      <text x="82" y="59" fontFamily="var(--font-ui)" fontSize="14" fontWeight="700" fill="#000">MULTI-CLIENT</text>
      <rect x="1010" y="440" width="200" height="46" rx="23" fill="#e9ccff" stroke="#000" strokeWidth="2" />
      <text x="1034" y="469" fontFamily="var(--font-ui)" fontSize="14" fontWeight="700" fill="#000">DURABLE STATE</text>
      <circle cx="330" cy="470" r="24" fill="#55db9c" stroke="#000" strokeWidth="2" />
      <path d="M330 456v28M316 470h28" stroke="#000" strokeWidth="2" strokeLinecap="round" />
      <circle cx="960" cy="60" r="12" fill="#5c4ade" stroke="#000" strokeWidth="2" />
    </svg>
  );
}

function QuickFigure() {
  return (
    <svg className="quick__figure" viewBox="0 0 628 340" preserveAspectRatio="xMidYMid meet" role="img" aria-label="A terminal sticker: install the checkout, then run agt.">
      <path d="M20 300 C 120 220 220 330 340 250 C 440 185 520 260 610 190" fill="none" stroke="#4da2ff" strokeWidth="30" strokeLinecap="round" />
      <rect x="14" y="18" width="470" height="240" rx="28" fill="#ffffff" stroke="#000" strokeWidth="2" />
      <path d="M14 66h470" stroke="#000" strokeWidth="2" />
      <circle cx="44" cy="42" r="7" fill="#fb4903" stroke="#000" strokeWidth="1.5" />
      <circle cx="66" cy="42" r="7" fill="#ffd731" stroke="#000" strokeWidth="1.5" />
      <circle cx="88" cy="42" r="7" fill="#55db9c" stroke="#000" strokeWidth="1.5" />
      <text x="116" y="47" fontFamily="var(--font-mono)" fontSize="13" fill="#000">agt · terminal</text>
      <text x="40" y="104" fontFamily="var(--font-mono)" fontSize="13" fill="#555"># from a checkout</text>
      <text x="40" y="134" fontFamily="var(--font-mono)" fontSize="14" fontWeight="700" fill="#000">$ uv pip install -e &quot;.[dev]&quot;</text>
      <text x="40" y="178" fontFamily="var(--font-mono)" fontSize="13" fill="#555"># start the daemon and the TUI</text>
      <text x="40" y="208" fontFamily="var(--font-mono)" fontSize="14" fontWeight="700" fill="#000">$ uv run agt</text>
      <rect x="40" y="220" width="10" height="16" fill="#000" />
      <rect x="380" y="82" width="196" height="56" rx="16" fill="#ffd731" stroke="#000" strokeWidth="2" />
      <text x="398" y="108" fontFamily="var(--font-ui)" fontSize="12" fontWeight="700" fill="#000">PYTHON 3.14.5+</text>
      <text x="398" y="124" fontFamily="var(--font-mono)" fontSize="10" fill="#000">textual tui</text>
      <rect x="420" y="160" width="170" height="46" rx="23" fill="#55db9c" stroke="#000" strokeWidth="2" />
      <text x="442" y="188" fontFamily="var(--font-ui)" fontSize="12" fontWeight="700" fill="#000">DAEMON ON</text>
      <circle cx="500" cy="270" r="26" fill="#e9ccff" stroke="#000" strokeWidth="2" />
      <path d="M500 252v36M482 270h36M487 257l26 26M513 257l-26 26" stroke="#000" strokeWidth="2" strokeLinecap="round" />
    </svg>
  );
}

export default function Home() {
  return (
    <>
      <SiteHeader links={navLinks} cta={{ href: "#quickstart", label: "Run agt" }} homeHref="#top" />

      <main id="top" className="landing">
        {/* ---------------------------------------------------------------- hero */}
        <section className="hero" data-enter="on" aria-labelledby="hero-title">
          <div className="wrap hero__inner">
            <div className="hero-text">
            <HeroRibbon />
            <Ticker />
            <div className="hero__kicker">
              <span className="kicker-fact">Python 3.14.5+</span>
              <span className="kicker-fact">Textual TUI</span>
            </div>
            <h1 className="hero__title display" id="hero-title">
              <span className="hero__title-line">Agent</span>
              <span className="hero__title-line">runtime</span>
              <span className="hero__title-sub">for Python developers</span>
            </h1>
            <p className="hero__lead lead">
              agt runs coding agents from one daemon: concurrent sessions, nested subagents and durable state in SQLite. Close the terminal; the work keeps going.
            </p>
            <div className="hero__actions">
              <a className="button button--primary" href="#quickstart">Run agt <span className="button__arrow" aria-hidden="true">↘</span></a>
              <a className="button button--ghost" href="#architecture">Read the architecture</a>
            </div>
            <div className="hero__install">
              <code>$ uv run agt</code>
              <span className="hero__install-note">from a checkout</span>
            </div>
            <span className="sticker sticker--a hero__sticker" aria-hidden="true">Multi-session</span>
            <span className="sticker sticker--b hero__sticker" aria-hidden="true">Daemon-owned</span>
            <span className="sticker sticker--c hero__sticker" aria-hidden="true"><span className="pill__dot" />Running</span>
            <span className="sticker sticker--d hero__sticker" aria-hidden="true">✻</span>
            <span className="sticker sticker--e hero__sticker" aria-hidden="true">SDK</span>
            </div>
          </div>
        </section>

        {/* ---------------------------------------------------------------- the window */}
        <section id="runtime" className="ground-white" aria-labelledby="runtime-title">
          <div className="wrap">
            <div className="window-lead-row">
              <div>
                <h2 className="h2" id="runtime-title">Every agent has a window.</h2>
                <p className="lead">Attach as many TUIs as you like to the same runtime. Every screen is a client; none of them owns the state.</p>
              </div>
            </div>
            <TerminalWindow />
          </div>
        </section>

        {/* ---------------------------------------------------------------- architecture */}
        <section id="architecture" className="ground-concrete" aria-labelledby="architecture-title">
          <div className="wrap">
            <div className="section-head">
              <div>
                <h2 className="h2" id="architecture-title">One daemon owns every agent.</h2>
                <p className="lead">The TUI, the CLI and your agent processes are peers on a versioned Unix socket. State, permissions and supervision stay in the daemon.</p>
              </div>
            </div>
            <ArchDiagram />
          </div>
        </section>

        {/* ---------------------------------------------------------------- moment */}
        <section id="statement" className="statement" data-moment="word-highlight" aria-labelledby="statement-title">
          <div className="wrap">
            <StatementRibbon />
            <span className="kicker-fact">The runtime&apos;s promise</span>
            <h2 className="mo-wh__text" id="statement-title">
              Close the terminal. The agents keep working, the sessions stay open, and every event is <strong>on disk</strong> when you return.
            </h2>
            <div className="statement__foot">
              <p className="lead">Sessions, events and permission decisions live in the daemon&apos;s SQLite database.</p>
              <a className="link link-row" href="#architecture">Read the architecture <span className="arrow" aria-hidden="true">→</span></a>
            </div>
          </div>
        </section>

        {/* ---------------------------------------------------------------- features */}
        <section id="features" className="ground-white" aria-labelledby="features-title">
          <div className="wrap">
            <div className="section-head">
              <h2 className="h2" id="features-title">What the runtime handles.</h2>
            </div>
            <FeatureStrip />
            <div className="cards">
              <div className="card card--span6 card--lav">
                <span className="card__icon"><FeatureIcon kind="sessions" /></span>
                <h3>Sessions that outlive the window</h3>
                <p>Sessions, turns and events are durable in SQLite, with replay and filtering when you come back.</p>
                <span className="card__tag">SQLite · WAL</span>
              </div>
              <div className="card card--span6 card--mint">
                <span className="card__icon"><FeatureIcon kind="subagents" /></span>
                <h3>Subagents that nest</h3>
                <p>Agents spawn agents to a depth and concurrency you configure, each in its own Git worktree.</p>
                <span className="card__tag">Depth + worktrees</span>
              </div>
              <div className="card card--span6 card--sky">
                <span className="card__icon"><FeatureIcon kind="broker" /></span>
                <h3>A broker with receipts</h3>
                <p>Queues, competing consumers, pub/sub, ACK/NACK, retries and dead-letter queues over Unix sockets.</p>
                <span className="card__tag">MPMC</span>
              </div>
              <div className="card card--span6">
                <span className="card__icon"><FeatureIcon kind="permissions" /></span>
                <h3>Permissions on a leash</h3>
                <p>The runtime enforces allow, deny and ask policies before a tool runs, and keeps every approval on record.</p>
                <span className="card__tag">Allow · deny · ask</span>
              </div>
            </div>
          </div>
        </section>

        {/* ---------------------------------------------------------------- quickstart */}
        <section id="quickstart" className="ground-sky" aria-labelledby="quickstart-title">
          <div className="wrap">
            <div className="quick">
              <div className="quick__intro">
                <h2 className="h2" id="quickstart-title">Install the agent runtime.</h2>
                <p className="lead">Python 3.14.5+. The CLI starts a daemon if none is running, then opens the TUI.</p>
                <Link className="button button--ghost" href="/docs/">Open the docs <span className="button__arrow" aria-hidden="true">↗</span></Link>
                <QuickFigure />
              </div>
              <div className="quick__panel">
                <div className="code-card">
                  <div className="code-card__bar">
                    <span>Terminal · from a checkout</span>
                    <CopyButton value={'uv pip install -e ".[dev]"\nuv run agt'} label="Copy the setup commands" />
                  </div>
                  <pre><code><span className="c-comment"># install the project and its dev tools</span>{"\n"}<span className="c-prompt">$</span> uv pip install -e &quot;.[dev]&quot;{"\n\n"}<span className="c-comment"># start the daemon and open the TUI</span>{"\n"}<span className="c-prompt">$</span> uv run agt</code></pre>
                </div>
                <div className="warn-card">
                  <span className="warn-mark" aria-hidden="true">!</span>
                  <div>
                    <strong>uvx agt is another project.</strong>
                    The agt name on PyPI belongs to an unrelated package. Run this checkout with uv run agt.
                  </div>
                </div>
                <div className="code-card code-card--quiet quick__extra">
                  <div className="code-card__bar">
                    <span>More terminal</span>
                  </div>
                  <pre><code><span className="c-prompt">$</span> agt daemon   <span className="c-comment"># run the runtime standalone</span>{"\n"}<span className="c-prompt">$</span> agt attach   <span className="c-comment"># a second TUI, same runtime</span>{"\n"}<span className="c-prompt">$</span> agt status   <span className="c-comment"># inspect it from anywhere</span></code></pre>
                </div>
              </div>
            </div>
            <div className="quick__links">
              <Link className="pill" href="/docs/latest/architecture/">Architecture</Link>
              <Link className="pill" href="/docs/latest/ipc-protocol/">IPC protocol</Link>
              <Link className="pill" href="/docs/latest/broker/">Broker</Link>
              <Link className="pill" href="/docs/latest/agent-sdk/">Agent SDK</Link>
              <Link className="pill" href="/docs/latest/headless-cli/">Headless CLI</Link>
            </div>
          </div>
        </section>
      </main>

      {/* ---------------------------------------------------------------- close + footer */}
      <footer className="closing" id="docs">
        <div className="wrap">
          <div className="closing__top">
            <h2 className="closing__title display" id="closing-title">
              <span>Run</span>
              <span>agt.</span>
            </h2>
            <div className="closing__actions">
              <a className="button button--primary" href="#quickstart">Run agt <span className="button__arrow" aria-hidden="true">↗</span></a>
              <p>Python 3.14.5+ · MIT License · Textual TUI</p>
            </div>
          </div>
          <div className="closing__body">
          <div className="closing__grid">
            <div className="closing__brand">
              <a className="nav__logo" href="#top" aria-label="agt home"><Mark size={24} />agt</a>
              <p>Autonomous coding-agent runtime and multi-session terminal UI, implemented entirely in Python.</p>
            </div>
            <div className="closing__col">
              <h3>Product</h3>
              <ul>
                <li><a className="link" href="#runtime">Runtime</a></li>
                <li><a className="link" href="#architecture">Architecture</a></li>
                <li><a className="link" href="#features">Features</a></li>
                <li><a className="link" href="#quickstart">Quickstart</a></li>
              </ul>
            </div>
            <div className="closing__col">
              <h3>Docs</h3>
              <ul>
                <li><Link className="link" href="/docs/latest/architecture/">Architecture</Link></li>
                <li><Link className="link" href="/docs/latest/ipc-protocol/">IPC protocol</Link></li>
                <li><Link className="link" href="/docs/latest/broker/">Broker</Link></li>
                <li><Link className="link" href="/docs/latest/agent-sdk/">Agent SDK</Link></li>
                <li><Link className="link" href="/docs/latest/headless-cli/">Headless CLI</Link></li>
              </ul>
            </div>
            <div className="closing__col closing__col--wide">
              <h3>Elsewhere</h3>
              <ul>
                <li><a className="link" href={repo}>GitHub</a></li>
                <li><a className="link" href={repo + "/blob/main/docs/keyboard-shortcuts.md"}>Keyboard shortcuts</a></li>
                <li><Link className="link" href="/docs/">Docs index</Link></li>
              </ul>
            </div>
          </div>
          <div className="closing__legal">
            <span><Mark size={14} /> © 2026 agt contributors · MIT License</span>
            <span>Python agent runtime · Textual TUI · daemon-owned state</span>
          </div>
          </div>
        </div>
      </footer>
    </>
  );
}
