import { useEffect, useRef } from "react";
import Lenis from "lenis";
import { gsap } from "gsap";
import { ScrollTrigger } from "gsap/ScrollTrigger";

gsap.registerPlugin(ScrollTrigger);

// Real SKY content only. No fabricated scan results: the stack shows
// placeholder checks until the backend returns real monitoring data.
const LATEST = [
  { title: "BROKEN LINKS", note: "Internal and external link checks with source-page evidence", color: "#5fb3e0" },
  { title: "SSL WATCH", note: "Certificate issuer, expiry and hostname verification", color: "#ffd46e" },
  { title: "UPTIME", note: "HTTP availability from real observations, with incident timelines", color: "#8fc6e8" },
  { title: "HEALTH SCORE", note: "Weighted 0-100 score built from documented rules", color: "#22c3d6" },
  { title: "AI REPAIR", note: "Explanations grounded in the scan evidence you can inspect", color: "#ffffff" },
];

const FEATURES = [
  { h: "Monitor", p: "Scheduled uptime, response time, DNS and TLS checks for every site you add." },
  { h: "Detect", p: "Broken links, redirect chains, HTTP errors, SSL and metadata problems, each with evidence." },
  { h: "Repair", p: "Prioritized fixes and AI explanations that cite the exact scan data behind them." },
];

export default function Landing() {
  const stackRef = useRef<HTMLDivElement>(null);
  const pinRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const lenis = reduce ? null : new Lenis({ lerp: 0.165, wheelMultiplier: 1.25 });
    const raf = (t: number) => { lenis?.raf(t * 1000); };
    gsap.ticker.add(raf);
    gsap.ticker.lagSmoothing(0);
    lenis?.on("scroll", ScrollTrigger.update);

    const ctx = gsap.context(() => {
      const cards = gsap.utils.toArray<HTMLElement>(".card");
      const mm = gsap.matchMedia();
      mm.add("(min-width: 992px)", () => {
        const tl = gsap.timeline({ paused: true });
        cards.forEach((card, i) => {
          gsap.set(card, { z: -i * 120, y: -i * 40, zIndex: cards.length - i });
        });
        // Each card except the last drops away, and the rest move forward.
        cards.slice(0, -1).forEach((card, b) => {
          tl.to(card, { y: "+=" + window.innerHeight * 0.9, duration: 1, ease: "power2.in" }, b);
          tl.to(card, { autoAlpha: 0, duration: 0.25, ease: "none" }, b + 0.7);
          for (let c = b + 1; c < cards.length; c++) {
            tl.to(cards[c], { z: -(c - b - 1) * 120, y: -(c - b - 1) * 40, duration: 1, ease: "none" }, b);
          }
        });
        ScrollTrigger.create({
          trigger: stackRef.current,
          start: "top top",
          end: () => "+=" + window.innerHeight * 1.2 * (cards.length - 1),
          pin: pinRef.current,
          pinSpacing: true,
          scrub: 0.3,
          invalidateOnRefresh: true,
          onUpdate: (self) => tl.progress(self.progress),
        });
      });
      mm.add("(prefers-reduced-motion: reduce)", () => {});
      gsap.from(".hero-content > *", { y: 24, autoAlpha: 0, duration: 0.8, ease: "expo.out", stagger: 0.12 });
    });

    const onLoad = () => ScrollTrigger.refresh();
    window.addEventListener("load", onLoad);
    return () => {
      window.removeEventListener("load", onLoad);
      gsap.ticker.remove(raf);
      lenis?.destroy();
      ctx.revert();
    };
  }, []);

  return (
    <>
      <nav className="nav">
        <a href="#top" className="logo">SKY</a>
        <div className="pill">
          <a href="#latest">Monitor</a>
          <a href="#features">Features</a>
          <a href="#pricing">Pricing</a>
        </div>
        <a href="/login" className="cta">Log in</a>
      </nav>

      <header className="hero" id="top">
        <div className="hero-content">
          <h1>
            Your website deserves <span className="serif">better</span> than guesswork.
          </h1>
          <p className="lede">
            Monitor website health, catch broken links, detect downtime and resolve problems before they affect your visitors.
          </p>
          <div className="btn-row">
            <a href="/signup" className="btn primary">Start Monitoring</a>
            <a href="#latest" className="btn secondary">Explore Features</a>
          </div>
        </div>
      </header>

      <section className="section latest" id="latest" ref={stackRef}>
        <div className="latest-copy">
          <p className="eyebrow">Built for every check that matters</p>
          <h2>
            What <span className="serif">SKY</span> watches
          </h2>
          <p className="lede">Scroll to step through each check SKY runs on your sites.</p>
        </div>
        <div className="stage" ref={pinRef}>
          {LATEST.map((item) => (
            <article key={item.title} className="card" style={{ background: item.color, color: item.color === "#ffffff" ? "var(--ink)" : "var(--ink)" }}>
              <div className="card-meta">
                <span>{item.title}</span>
                <small>{item.note}</small>
              </div>
            </article>
          ))}
        </div>
      </section>

      <section className="section team" id="features">
        <h2>
          Meet the <span className="serif">flow</span>
        </h2>
        <div className="features">
          {FEATURES.map((f) => (
            <div key={f.h} className="feature">
              <h3>{f.h}</h3>
              <p>{f.p}</p>
            </div>
          ))}
        </div>
        <p className="empty-note" style={{ marginTop: "2rem" }}>
          Add a website to see live scan results here. Nothing is shown until SKY has real data.
        </p>
      </section>
    </>
  );
}
