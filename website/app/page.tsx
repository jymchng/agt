import Image from "next/image";
import { CodeCopyButton, SiteNavigation } from "./components";

const repo = "https://github.com/jymchng/agt";

function Mark({ small = false }: { small?: boolean }) {
  return <Image className={small ? "mark mark-small" : "mark"} src="/brand/agt-mark.svg" width={small ? 21 : 28} height={small ? 21 : 28} alt="" priority={!small} />;
}

function RuntimeTrace() {
  return (
    <figure className="trace" aria-labelledby="trace-title">
      <figcaption className="trace-head" id="trace-title"><span>RUNTIME OWNERSHIP</span><span className="trace-status">PYTHON · UNIX SOCKET IPC</span></figcaption>
      <div className="client-row">
        <div className="trace-node"><span className="node-index">01</span><strong>Textual TUI</strong><span className="node-detail">attach or close</span></div>
        <div className="trace-node"><span className="node-index">02</span><strong>CLI client</strong><span className="node-detail">same protocol · peer</span></div>
      </div>
      <div className="socket-line"><span>VERSIONED IPC</span><span className="socket-rule" aria-hidden="true"><i /></span><span>UNIX DOMAIN SOCKET</span></div>
      <div className="daemon-node"><div className="daemon-label"><span className="node-index">STATE OWNER</span><strong>agt daemon</strong></div><div className="daemon-facts"><span>sessions</span><span>events</span><span>permissions</span><span>workspaces</span></div><span className="daemon-note">DURABLE STATE</span></div>
      <div className="agent-branch" aria-label="The daemon supervises independent agent processes"><div className="branch-line"/><div className="agent-row">
        <div className="agent-node"><Mark small/><span><b>Agent process</b><small>isolated worktree</small></span><i>01</i></div>
        <div className="agent-node"><Mark small/><span><b>Agent process</b><small>recovery policy</small></span><i>02</i></div>
        <div className="agent-node agent-more"><span>+ more</span><small>concurrent sessions</small></div>
      </div></div>
      <div className="trace-foot"><span>CLIENTS COME AND GO</span><span>THE WORK CONTINUES</span></div>
    </figure>
  );
}

function SessionWindow() {
  const rows = [["AL", "Retry broker delivery", "Working", "now"], ["MC", "Permission handling", "Needs input", "2m"], ["JS", "Persist turn events", "Running", "4m"], ["RK", "Isolate agent worktrees", "Open", "8m"], ["NB", "Attach a second TUI", "Done", "12m"], ["OM", "Stream tool output", "Done", "18m"]];
  return <div className="product-window" role="img" aria-label="Illustrative agt runtime with several sessions and an active agent turn">
    <div className="window-top"><span className="window-brand"><Mark small/> agt</span><span>/ Sessions</span><span className="window-online"><i/> daemon connected</span></div>
    <div className="window-body"><aside className="window-sidebar"><b className="is-selected">Sessions <span>6</span></b><b>Agents <span>3</span></b><b>Processes</b><b>Events</b><small>WORKSPACE<br/><strong>agt / main</strong></small></aside>
      <div className="session-list"><div className="list-head"><span>AGENT</span><span>CURRENT TASK</span><span>STATE</span></div>{rows.map(([name,task,state,time],i)=><div className="session-row" key={name}><i className={'avatar tone-'+(i%4)}>{name}</i><b>Agent {name}</b><span>{task}</span><em>{state}</em><small>{time}</small></div>)}</div>
      <aside className="turn-pane"><div className="turn-head"><Mark small/><span><b>broker-retry</b><small>main · turn 08</small></span><i>RUNNING</i></div><div className="turn-copy"><p><b>❯</b> Trace the retry path in broker/ and explain when a message is dead-lettered.</p><small>⎿ Reading broker/retry.py · 3 files</small><blockquote>Retries use the configured backoff. After the delivery limit, the broker moves the message to its dead-letter queue.</blockquote><span className="turn-files">broker/retry.py · test_retry_policy.py</span></div><div className="turn-input">Message this session <span>↗</span></div></aside>
    </div><div className="window-bottom"><span>STATE OWNER <b>agt daemon</b></span><span>CLIENTS MAY DISCONNECT</span></div>
  </div>;
}


export default function Home() {
  return (
    <main id="top" data-type="software" data-radius="sharp" data-buttons="solid" data-motion="live">
      <header className="site-nav">
        <a className="wordmark" href="#top" aria-label="agt home"><Mark /><span>agt</span></a>
        <SiteNavigation />
      </header>

      <section className="opening hero" data-enter aria-labelledby="page-title">
        <aside className="margin-note">
          <span className="margin-key">PLATE 01</span>
          <span className="margin-rule" />
          <span>RUNTIME<br />BOUNDARY</span>
          <span className="margin-coordinate">PY / 3.12+</span>
        </aside>
        <div className="opening-main">
          <div className="opening-copy">
            <h1 id="page-title">Agent runtime<br /><em>for coding agents.</em></h1>
            <p className="opening-summary">Run coding agents across sessions and terminals. The daemon keeps their state when the interface closes.</p>
            <div className="opening-actions">
              <a className="primary-action" href="#quickstart">Run agt <span className="action-arrow" aria-hidden="true">↘</span></a>
              <a className="text-action" href="#architecture">Read the architecture <span className="action-arrow" aria-hidden="true">↗</span></a>
            </div>
          </div>
          <RuntimeTrace />
          <div className="hero-install">
            <span>FROM A REPOSITORY CHECKOUT</span>
            <code>$ uv run agt</code>
            <CodeCopyButton value="uv run agt" />
            <a href="#quickstart">Install steps <span className="action-arrow" aria-hidden="true">↘</span></a>
          </div>
        </div>
      </section>

      <section className="section moment-section" data-moment="word-highlight" aria-labelledby="moment-title"><div className="wrap"><p className="t-label">RUNTIME BOUNDARY</p><h2 id="moment-title" className="mo-wh__text">Close the terminal. <strong>The daemon keeps the session and its work.</strong></h2></div></section>

      <section className="quickstart-section" id="quickstart" aria-labelledby="quickstart-title">
        <div className="section-index"><span>02</span><span>GET A RUNTIME<br />ON YOUR MACHINE</span></div>
        <div className="quickstart-body">
          <div className="quickstart-intro">
            <h2 id="quickstart-title">One command to<br />open the control room.</h2>
            <p>Install this repository into its project environment, then launch the terminal UI. Requires Python 3.12+.</p>
          </div>
          <div className="install-block">
            <div className="install-label"><span>TERMINAL · REPOSITORY CHECKOUT</span><CodeCopyButton value={'uv pip install -e ".[dev]"\nuv run agt'} label="Copy setup commands" /></div>
            <pre><code><span className="code-comment"># install the project and development tools</span>{"\n"}<span className="code-prompt">$</span> uv pip install -e &quot;.[dev]&quot;{"\n\n"}<span className="code-comment"># start agt</span>{"\n"}<span className="code-prompt">$</span> uv run agt</code></pre>
            <div className="install-bottom"><span>THE CLI STARTS A DAEMON IF NONE IS RUNNING</span><a href={repo + "#quickstart"} target="_blank" rel="noreferrer">Full quickstart <span className="action-arrow" aria-hidden="true">↗</span></a></div>
          </div>
          <aside className="package-warning"><span className="warning-mark">!</span><p><strong>Use the checkout, not uvx agt.</strong> The `agt` name on PyPI belongs to an unrelated project. `uv run agt` runs this repository.</p><a href={repo + "#install"} target="_blank" rel="noreferrer">Install note <span className="action-arrow" aria-hidden="true">↗</span></a></aside>
        </div>
      </section>

      <section className="trace-section" id="runtime" aria-labelledby="runtime-title">
        <div className="section-index"><span>03</span><span>WHAT THE<br />RUNTIME DOES</span></div>
        <div className="trace-section-body">
          <div className="trace-section-heading"><div><h2 id="runtime-title">A turn is only<br />one part of the runtime.</h2></div><p>The daemon owns sessions, agent processes and durable events. Clients attach over a versioned Unix-socket protocol.</p></div>
          <SessionWindow />
          <div className="capability-line">
            <div><span className="cap-number">01</span><strong>Multi-session</strong><p>Independent root agents, with nested subagents.</p></div>
            <div><span className="cap-number">02</span><strong>Supervised processes</strong><p>Independent agent processes with recovery policies.</p></div>
            <div><span className="cap-number">03</span><strong>Durable messaging</strong><p>Broker queues, acknowledgements, retries, and dead letters.</p></div>
            <div><span className="cap-number">04</span><strong>Workspace isolation</strong><p>Per-agent Git worktrees inside shared workspaces.</p></div>
          </div>
        </div>
      </section>

      <section className="architecture-section" id="capabilities" aria-labelledby="architecture-title">
        <div className="section-index"><span>04</span><span>FOLLOW THE<br />OWNERSHIP LINE</span></div>
        <div className="architecture-body">
          <div><h2 id="architecture-title">Agents, messages and workspaces.<br /></h2><p className="architecture-copy">The TUI, CLI and agent processes connect over a versioned Unix-socket protocol. The daemon owns persistence and supervises agent work.</p></div>
          <div className="boundary-list">
            <div><span>CLIENTS</span><strong>TUI · CLI · agents</strong><small>Disposable, independently connected</small></div>
            <div className="boundary-arrow"><span className="down-arrow" aria-hidden="true" /> versioned IPC over a Unix socket</div>
            <div className="boundary-owner"><span>OWNER</span><strong>Runtime daemon</strong><small>Sessions · broker · permissions · workspaces</small></div>
            <div className="boundary-arrow"><span className="down-arrow" aria-hidden="true" /> durable state and supervised processes</div>
            <div><span>STORAGE</span><strong>SQLite · event history · worktrees</strong><small>Survives the closing of a client</small></div>
          </div>
          <div className="doc-links"><a href="/docs/0.1.0/architecture.md">Architecture <span className="action-arrow" aria-hidden="true">↗</span></a><a href="/docs/0.1.0/ipc-protocol.md">IPC protocol <span className="action-arrow" aria-hidden="true">↗</span></a><a href="/docs/0.1.0/broker.md">Message broker <span className="action-arrow" aria-hidden="true">↗</span></a><a href="/docs/0.1.0/agent-sdk.md">Build an agent <span className="action-arrow" aria-hidden="true">↗</span></a><a href="/docs/0.1.0/headless-cli.md">Headless CLI <span className="action-arrow" aria-hidden="true">↗</span></a></div>
        </div>
      </section>

      <section className="closing-section" id="architecture" aria-labelledby="closing-title">
        <div className="closing-mark"><Mark /></div>
        <div><h2 id="closing-title">Start with the runtime.<br /><em></em></h2></div>
        <div className="closing-action"><a className="primary-action" href="#quickstart">Run agt <span className="action-arrow" aria-hidden="true">↗</span></a><p>Python 3.12+ · MIT License · Textual TUI</p></div>
      </section>

      <footer className="site-footer"><a className="footer-brand" href="#top"><Mark small /> agt</a><span>Runtime state belongs to the daemon.</span><a className="github-icon-link" href={repo} target="_blank" rel="noreferrer" aria-label="agt source on GitHub">
        <svg aria-hidden="true" viewBox="0 0 16 16" focusable="false"><path d="M8 .7a7.3 7.3 0 0 0-2.31 14.23c.37.07.5-.16.5-.36v-1.4c-2.04.45-2.47-.87-2.47-.87-.33-.85-.81-1.08-.81-1.08-.67-.46.05-.45.05-.45.74.05 1.13.76 1.13.76.66 1.13 1.73.8 2.15.61.07-.48.26-.8.47-.99-1.63-.19-3.34-.82-3.34-3.63 0-.8.29-1.45.76-1.96-.08-.19-.33-.93.07-1.94 0 0 .62-.2 2.01.75A7 7 0 0 1 8 4.12c.62 0 1.24.08 1.82.25 1.4-.95 2.01-.75 2.01-.75.4 1.01.15 1.75.07 1.94.48.51.76 1.16.76 1.96 0 2.82-1.71 3.44-3.35 3.62.27.23.5.68.5 1.37v2.03c0 .2.13.43.5.36A7.3 7.3 0 0 0 8 .7Z" /></svg>
      </a><span className="footer-copy">© agt contributors · MIT</span></footer>
    </main>
  );
}
