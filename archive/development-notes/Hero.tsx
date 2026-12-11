'use client';

import React, { useEffect, useRef, useState, useCallback } from 'react';
import {
  animate,
  createTimeline,
  createScope,
  stagger,
  cubicBezier,
} from 'animejs';
import './Hero.css';

/**
 * Total entrance timeline duration in milliseconds.
 * Calculated as: Max start time (580ms) + Max child duration (450ms) = 1030ms ~ 1050ms.
 */
export const TOTAL_TIMELINE_DURATION_MS = 1050;

/**
 * Standard cubic-bezier easing matching the reference bundle L4 = [0.22, 1, 0.36, 1].
 */
const CUBIC_EASE = cubicBezier(0.22, 1, 0.36, 1);

export interface IncidentStage {
  id: string;
  step: string;
  title: string;
  badge: string;
  badgeType: 'critical' | 'intel' | 'success';
  detail: string;
  side: 'left' | 'right';
}

const INCIDENT_STAGES: IncidentStage[] = [
  {
    id: 'stage-1',
    step: '01',
    title: 'Alert Ingestion',
    badge: 'P1 CRITICAL',
    badgeType: 'critical',
    detail: 'IR-001 registration-api: 21.3% error rate spiked',
    side: 'right',
  },
  {
    id: 'stage-2',
    step: '02',
    title: 'Parallel Investigation',
    badge: '3 ANALYSTS',
    badgeType: 'intel',
    detail: 'ThreadPool concurrent query: Logs, Metrics, Deploys',
    side: 'left',
  },
  {
    id: 'stage-3',
    step: '03',
    title: 'Evidence Fusion & Guardrails',
    badge: '98% CONFIDENCE',
    badgeType: 'intel',
    detail: 'CFG-204 pool size reduction precedes error onset within window',
    side: 'right',
  },
  {
    id: 'stage-4',
    step: '04',
    title: 'Human Approval Gate',
    badge: 'AWAITING DECISION',
    badgeType: 'critical',
    detail: 'Proposed: revert_config (CFG-204) on registration-api',
    side: 'left',
  },
  {
    id: 'stage-5',
    step: '05',
    title: 'Remediation & Verification',
    badge: 'RECOVERED',
    badgeType: 'success',
    detail: 'error_rate_pct dropped to 0.35% (nominal < 2.0%)',
    side: 'right',
  },
];

export const Hero: React.FC = () => {
  const rootRef = useRef<HTMLDivElement>(null);
  const resolveBtnRef = useRef<HTMLButtonElement>(null);
  const spotRef = useRef<HTMLDivElement>(null);

  const [activeStage, setActiveStage] = useState<number>(3); // Default on Approval Gate
  const [resolved, setResolved] = useState<boolean>(false);

  // Spotlight mouse-tracking across the floor grid (runs outside React state to avoid repainting)
  const handlePointerMove = useCallback((e: React.PointerEvent<HTMLElement>) => {
    if (e.pointerType !== 'mouse' || !spotRef.current) return;
    const rect = e.currentTarget.getBoundingClientRect();
    const x = e.clientX - rect.left - 190;
    const y = e.clientY - rect.top - 190;
    spotRef.current.style.transform = `translate3d(${x}px, ${y}px, 0)`;
    spotRef.current.dataset.active = 'true';
  }, []);

  const handlePointerLeave = useCallback(() => {
    if (!spotRef.current) return;
    spotRef.current.dataset.active = 'false';
  }, []);

  // Handle interactive "Resolve / Approve Fix" action with Anime.js v4 pulse
  const handleResolveClick = useCallback(() => {
    if (resolveBtnRef.current) {
      // anime.js call: GPU-composited scale pulse on button click
      animate(resolveBtnRef.current, {
        scale: [1, 0.94, 1.05, 1],
        duration: 320,
        ease: 'outQuad',
      });
    }
    setResolved((prev) => !prev);
    setActiveStage(4);
  }, []);

  useEffect(() => {
    if (!rootRef.current) return;

    // 1. Accessibility check: If reduced motion requested, do not run entrance animations
    const prefersReducedMotion = window.matchMedia(
      '(prefers-reduced-motion: reduce)'
    ).matches;
    if (prefersReducedMotion) return;

    // 2. Anime.js v4 Scoped Timeline: all selectors scoped strictly inside rootRef
    const scope = createScope({ root: rootRef.current });

    scope.add(() => {
      // Create master entrance timeline
      const tl = createTimeline({
        autoplay: true,
        defaults: {
          ease: CUBIC_EASE,
        },
      });

      // Anime.js call #1: Eyebrow status pill entrance
      // Start: 100ms | Duration: 400ms | Matches reference yr(0.1)
      tl.add(
        '.hero-eyebrow',
        {
          opacity: [0, 1],
          y: [18, 0],
          duration: 400,
        },
        100
      );

      // Anime.js call #2: Headline H1 entrance
      // Start: 180ms | Duration: 450ms | Matches reference yr(0.18)
      tl.add(
        '.hero-headline',
        {
          opacity: [0, 1],
          y: [20, 0],
          duration: 450,
        },
        180
      );

      // Anime.js call #3: Subheadline description entrance
      // Start: 300ms | Duration: 450ms | Matches reference yr(0.3)
      tl.add(
        '.hero-subheadline',
        {
          opacity: [0, 1],
          y: [18, 0],
          duration: 450,
        },
        300
      );

      // Anime.js call #4: Action CTA buttons entrance
      // Start: 400ms | Duration: 420ms | Matches reference yr(0.4)
      tl.add(
        '.hero-ctas',
        {
          opacity: [0, 1],
          y: [16, 0],
          duration: 420,
        },
        400
      );

      // Anime.js call #5: Core visual central 3D isometric stack entrance
      // Start: 200ms | Duration: 550ms | Matches reference .n3-enter
      tl.add(
        '.hero-core-visual',
        {
          opacity: [0, 1],
          scale: [0.96, 1],
          duration: 550,
        },
        200
      );

      // Anime.js call #6: Exploded stage cards staggered entrance
      // Start: 500ms | Duration: 450ms | 50ms stagger per card | Matches reference spring stagger
      tl.add(
        '.hero-stage-card',
        {
          opacity: [0, 1],
          y: [18, 0],
          duration: 450,
          delay: stagger(50),
        },
        500
      );

      // Anime.js call #7: Stats / Metrics grid entrance
      // Start: 580ms | Duration: 450ms | Matches reference yr(0.58)
      tl.add(
        '.hero-stats',
        {
          opacity: [0, 1],
          y: [16, 0],
          duration: 450,
        },
        580
      );
    });

    // 3. Cleanup on unmount / React StrictMode: reverts DOM properties and kills timelines
    return () => {
      scope.revert();
    };
  }, []);

  return (
    <div ref={rootRef} className="n3-root n3-bg">
      {/* Background isometric floor grid & pointer-following spotlight */}
      <svg
        aria-hidden="true"
        className="n3-floor-grid"
        width="100%"
        height="100%"
      >
        <defs>
          <pattern
            id="n3-grid-pattern"
            width="84"
            height="48"
            patternUnits="userSpaceOnUse"
          >
            <path
              d="M0 24L42 0L84 24M0 24L42 48L84 24"
              fill="none"
              stroke="#334155"
              strokeWidth="0.8"
            />
          </pattern>
        </defs>
        <rect width="100%" height="100%" fill="url(#n3-grid-pattern)" />
      </svg>

      <div
        ref={spotRef}
        aria-hidden="true"
        className="n3-floor-spot"
        data-active="false"
      >
        <svg width="100%" height="100%">
          <defs>
            <pattern
              id="n3-grid-spot"
              width="84"
              height="48"
              patternUnits="userSpaceOnUse"
            >
              <path
                d="M0 24L42 0L84 24M0 24L42 48L84 24"
                fill="none"
                stroke="#ff7a2f"
                strokeWidth="1.2"
              />
            </pattern>
          </defs>
          <rect width="100%" height="100%" fill="url(#n3-grid-spot)" />
        </svg>
      </div>

      <header className="sticky top-0 z-40 border-b border-slate-800/60 bg-slate-950/70 backdrop-blur-md">
        <div className="n3-frame flex h-16 items-center justify-between">
          <div className="flex items-center gap-3">
            <div className="flex size-9 items-center justify-center rounded-xl bg-gradient-to-br from-orange-500 to-amber-600 shadow-lg shadow-orange-500/20">
              <svg
                className="size-5 text-white"
                fill="none"
                viewBox="0 0 24 24"
                stroke="currentColor"
                strokeWidth="2"
              >
                <path
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  d="M9 12l2 2 4-4m5.618-4.016A11.955 11.955 0 0112 2.944a11.955 11.955 0 01-8.618 3.04A12.02 12.02 0 003 9c0 5.591 3.824 10.29 9 11.622 5.176-1.332 9-6.03 9-11.622 0-1.042-.133-2.052-.382-3.016z"
                />
              </svg>
            </div>
            <span className="text-base font-semibold tracking-tight text-slate-100">
              Incident Response Agent
            </span>
          </div>

          <nav
            aria-label="Main Navigation"
            className="hidden items-center gap-6 sm:flex"
          >
            <a
              href="#scenarios"
              className="text-sm font-medium text-slate-400 transition hover:text-slate-100"
            >
              Scenarios
            </a>
            <a
              href="#telemetry"
              className="text-sm font-medium text-slate-400 transition hover:text-slate-100"
            >
              Telemetry MCP
            </a>
            <a
              href="#approval"
              className="text-sm font-medium text-slate-400 transition hover:text-slate-100"
            >
              Approval Gate
            </a>
            <a
              href="#start"
              className="inline-flex h-9 items-center rounded-full bg-slate-800 px-4 text-xs font-medium text-slate-200 transition hover:bg-slate-700"
            >
              Live Demo
            </a>
          </nav>
        </div>
      </header>

      {/* Main Hero Section */}
      <section
        id="top"
        aria-labelledby="hero-title"
        onPointerMove={handlePointerMove}
        onPointerLeave={handlePointerLeave}
        className="n3-hero"
      >
        <div className="n3-frame grid w-full items-center gap-12 lg:grid-cols-[minmax(0,1fr)_minmax(0,1.15fr)] lg:gap-16">
          {/* Left Column: Copy & Actions */}
          <div className="flex flex-col justify-center">
            {/* 1. Eyebrow */}
            <div className="hero-eyebrow mb-4 flex items-center gap-2.5">
              <span className="relative flex size-2.5">
                <span className="absolute inline-flex size-full animate-ping rounded-full bg-orange-400 opacity-75" />
                <span className="relative inline-flex size-2.5 rounded-full bg-orange-500" />
              </span>
              <span className="text-xs font-semibold tracking-[0.2em] text-slate-400 uppercase">
                CRUSADERS · AUTONOMOUS FIRST RESPONDER
              </span>
            </div>

            {/* 2. Headline */}
            <h1
              id="hero-title"
              className="hero-headline n3-h1 text-slate-100"
            >
              The first hour of an incident,{' '}
              <span className="n3-accent">handled.</span>
            </h1>

            {/* 3. Subheadline */}
            <p className="hero-subheadline mt-6 max-w-xl text-base leading-relaxed text-slate-300 sm:text-lg">
              When an alert fires, it investigates logs, metrics and recent
              deploys in parallel, ranks the likely root causes, and pauses for
              human approval before any irreversible action.
            </p>

            {/* 4. Action Buttons */}
            <div className="hero-ctas mt-8 flex flex-wrap items-center gap-4">
              <button
                type="button"
                onClick={handleResolveClick}
                className="n3-btn-primary"
              >
                <span>Trigger Triage Simulation</span>
                <svg
                  className="size-4"
                  fill="none"
                  viewBox="0 0 24 24"
                  stroke="currentColor"
                  strokeWidth="2.5"
                  aria-hidden="true"
                >
                  <path
                    strokeLinecap="round"
                    strokeLinejoin="round"
                    d="M13 7l5 5m0 0l-5 5m5-5H6"
                  />
                </svg>
              </button>

              <a href="#how-it-works" className="n3-btn-secondary">
                <span className="grid size-5 place-items-center rounded-full border border-slate-400 text-slate-300">
                  <svg
                    className="size-2.5 fill-current"
                    viewBox="0 0 24 24"
                    aria-hidden="true"
                  >
                    <polygon points="5 3 19 12 5 21 5 3" />
                  </svg>
                </span>
                <span>See How It Works</span>
              </a>
            </div>

            {/* 5. Proof / Metrics Grid */}
            <dl className="hero-stats mt-12 grid grid-cols-3 gap-4 border-t border-slate-800/80 pt-6 sm:flex sm:items-center sm:gap-8">
              <div className="flex flex-col">
                <dd className="font-mono text-2xl font-bold tracking-tight text-slate-100">
                  &lt;30s
                </dd>
                <dt className="mt-0.5 text-xs font-medium text-slate-400">
                  Avg. Triage Time
                </dt>
              </div>
              <div className="flex flex-col border-l border-slate-800 pl-4 sm:pl-8">
                <dd className="font-mono text-2xl font-bold tracking-tight text-orange-400">
                  100%
                </dd>
                <dt className="mt-0.5 text-xs font-medium text-slate-400">
                  Human Approval Gate
                </dt>
              </div>
              <div className="flex flex-col border-l border-slate-800 pl-4 sm:pl-8">
                <dd className="font-mono text-2xl font-bold tracking-tight text-emerald-400">
                  0
                </dd>
                <dt className="mt-0.5 text-xs font-medium text-slate-400">
                  Unverified Fixes
                </dt>
              </div>
            </dl>
          </div>

          {/* Right Column: Interactive 3D Exploded Workflow Visual */}
          <div className="hero-core-visual relative flex w-full items-center justify-center py-6">
            <div className="relative w-full max-w-[560px]">
              {/* Central Isometric Stack Card */}
              <div className="n3-floating relative z-10 mx-auto w-full rounded-2xl border border-slate-700/60 bg-slate-900/90 p-5 shadow-2xl backdrop-blur-xl">
                <div className="flex items-center justify-between border-b border-slate-800 pb-3">
                  <div className="flex items-center gap-2">
                    <span className="size-2.5 rounded-full bg-red-500 animate-pulse" />
                    <span className="font-mono text-xs font-semibold text-slate-300">
                      INCIDENT WORKFLOW ENGINE
                    </span>
                  </div>
                  <span className="font-mono text-xs text-orange-400">
                    STAGE {activeStage + 1} OF 5
                  </span>
                </div>

                {/* Staggered Stage Items */}
                <div className="mt-4 space-y-2.5">
                  {INCIDENT_STAGES.map((stg, idx) => {
                    const isActive = activeStage === idx;
                    return (
                      <div
                        key={stg.id}
                        onClick={() => setActiveStage(idx)}
                        data-active={isActive ? 'true' : 'false'}
                        className="hero-stage-card n3-stage-card cursor-pointer"
                      >
                        <div className="flex items-center justify-between">
                          <div className="flex items-center gap-3">
                            <span className="font-mono text-xs font-semibold text-slate-500">
                              {stg.step}
                            </span>
                            <span
                              className={`text-sm font-medium ${
                                isActive ? 'text-orange-400' : 'text-slate-200'
                              }`}
                            >
                              {stg.title}
                            </span>
                          </div>

                          <span
                            className={
                              stg.badgeType === 'critical'
                                ? 'n3-badge-critical'
                                : stg.badgeType === 'success'
                                ? 'n3-badge-success'
                                : 'n3-badge-intel'
                            }
                          >
                            {stg.badge}
                          </span>
                        </div>

                        <p className="mt-1.5 text-xs text-slate-400 font-mono">
                          {stg.detail}
                        </p>
                      </div>
                    );
                  })}
                </div>

                {/* Interactive Human Approval Checkpoint in Card */}
                <div className="mt-4 rounded-xl border border-slate-800 bg-slate-950/60 p-3.5">
                  <div className="flex items-center justify-between">
                    <div>
                      <div className="text-xs font-medium text-slate-400">
                        Remediation Action
                      </div>
                      <div className="font-mono text-sm font-semibold text-slate-200">
                        revert_config (CFG-204)
                      </div>
                    </div>

                    <button
                      ref={resolveBtnRef}
                      type="button"
                      onClick={handleResolveClick}
                      className={`inline-flex items-center gap-1.5 rounded-lg px-3.5 py-2 text-xs font-semibold transition ${
                        resolved
                          ? 'bg-emerald-600 text-white'
                          : 'bg-orange-500 text-white hover:bg-orange-600'
                      }`}
                    >
                      {resolved ? (
                        <>
                          <svg
                            className="size-3.5"
                            fill="none"
                            viewBox="0 0 24 24"
                            stroke="currentColor"
                            strokeWidth="3"
                          >
                            <path
                              strokeLinecap="round"
                              strokeLinejoin="round"
                              d="M5 13l4 4L19 7"
                            />
                          </svg>
                          <span>Verified Recovered</span>
                        </>
                      ) : (
                        <>
                          <span>Approve Fix</span>
                          <span className="size-1.5 rounded-full bg-white" />
                        </>
                      )}
                    </button>
                  </div>
                </div>
              </div>

              {/* Ambient Radial Backlights */}
              <div
                aria-hidden="true"
                className="pointer-events-none absolute -inset-4 -z-10 rounded-full bg-gradient-to-r from-orange-500/15 via-amber-500/10 to-emerald-500/15 blur-3xl"
              />
            </div>
          </div>
        </div>
      </section>
    </div>
  );
};

export default Hero;
