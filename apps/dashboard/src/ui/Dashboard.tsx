const sections = ["Overview", "Intake", "Production", "Assets", "Quality", "Publishing"];

export function Dashboard() {
  return (
    <div className="layout">
      <aside className="sidebar">
        <a className="brand" href="#overview" aria-label="Video Engines home">
          <span className="brand-mark">V</span>
          <span>VIDEO<br />ENGINES</span>
        </a>
        <p className="nav-label">WORKSPACE</p>
        <nav aria-label="Workspace">
          {sections.map((section, index) => (
            <a
              className={`nav-link${index === 0 ? " active" : ""}`}
              href={index === 0 ? "#overview" : "#coming-soon"}
              aria-current={index === 0 ? "page" : undefined}
              key={section}
            >
              <span className="nav-icon" aria-hidden="true">{["◫", "↓", "◷", "▧", "✓", "↗"][index]}</span>
              {section}
              {index > 0 && <span className="soon">SOON</span>}
            </a>
          ))}
        </nav>
        <div className="sidebar-footer"><span className="status-dot" /> API connection is not configured</div>
      </aside>

      <main id="overview" className="main-content">
        <header className="topbar">
          <div className="breadcrumb">WORKSPACE <span>/</span> <strong>OVERVIEW</strong></div>
          <div className="topbar-meta"><span className="environment">DEVELOPMENT</span><span className="avatar">VE</span></div>
        </header>
        <section className="welcome">
          <div className="eyebrow"><span /> PRODUCTION WORKSPACE</div>
          <h1>Good morning.</h1>
          <p>Your production overview will appear here once the dashboard is connected to the Video Engines API.</p>
        </section>
        <section className="metrics" aria-label="Production summary">
          {["IN PROGRESS", "NEEDS ATTENTION", "READY TO REVIEW", "PUBLISHED"].map((label, index) => (
            <article className="metric" key={label}>
              <div className="metric-label"><span className={`metric-icon icon-${index}`} aria-hidden="true">{["◷", "!", "✓", "↗"][index]}</span>{label}</div>
              <div className="metric-value">—</div>
              <div className="metric-note">Waiting for API connection</div>
            </article>
          ))}
        </section>
        <section className="activity">
          <div className="section-heading"><div><span className="eyebrow">LIVE WORKFLOW</span><h2>Recent activity</h2></div><span className="muted">API not connected</span></div>
          <div className="empty-state"><div className="empty-art" aria-hidden="true"><span>◌</span><i /><b /></div><h3>No activity to show yet</h3><p>Connect the dashboard API to see editorial intake and production updates.</p></div>
        </section>
        <footer>VIDEO ENGINES <span>•</span> PRODUCTION CONTROL PLANE</footer>
      </main>
    </div>
  );
}
