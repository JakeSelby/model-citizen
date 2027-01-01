import {
  AppShell,
  Button,
  Text,
  NativeSelect,
  useMantineColorScheme,
} from "@mantine/core";
import { type ChangeEvent, type MouseEvent, useEffect, useRef, useState } from "react";
import { Navigate, NavLink, Route, Routes, useLocation } from "react-router-dom";

import { documentTitle, fallbackLocation, pageCommand, pageTitle } from "./navigation";
import { useChangesLiveRefresh } from "./changes/api";
import { ChangesPage } from "./changes/ChangesPage";
import { ToastProvider } from "./components/StudioKit";
import { LibraryPage } from "./library/LibraryPage";
import { SourcesPage } from "./pages/harness/SourcesPage";
import { RunDetailPage } from "./experiments/history/RunDetailPage";
import { RulesPage } from "./pages/harness/RulesPage";
import { HooksPage } from "./pages/harness/HooksPage";
import { HookDetailPage } from "./pages/harness/HookDetailPage";
import { TrendsPage } from "./reports/trends/TrendsPage";
import { SessionsPage } from "./pages/sessions/SessionsPage";
import { SessionDetailPage } from "./pages/sessions/SessionDetailPage";
import { FirstRunEntry } from "./firstrun/FirstRunEntry";
import { BaselinePage } from "./baseline/BaselinePage";
import { HomePage } from "./home/HomePage";
import { version } from "../package.json";
import { saveColorScheme, savedSchemeRead, type ColorScheme } from "./preferences";
import { LiveUpdateControls, LiveUpdatesProvider } from "./live/LiveUpdates";
import { EvalsPage } from "./evals/EvalsPage";
import { useHeaderHeight } from "./shell/headerHeight";
import { usePageArrival } from "./shell/pageArrival";
import { StudioNav } from "./shell/StudioNav";
import { RoutinesPage } from "./routines/RoutinesPage";
import { StancesPage } from "./pages/harness/StancesPage";
import { SkillsPage } from "./pages/harness/SkillsPage";
import { RolesPage } from "./pages/harness/RolesPage";
import { WorkflowsPage } from "./pages/harness/WorkflowsPage";

/** Sends an old bookmarked path to its page, and any unknown one Home, keeping query and fragment. */
function OldPathFallback() {
  return <Navigate replace to={fallbackLocation(useLocation())} />;
}

function StudioFrame() {
  const location = useLocation();
  const title = pageTitle(location.pathname);
  const command = pageCommand(location.pathname);
  const { colorScheme, setColorScheme } = useMantineColorScheme();
  const [themeReady, setThemeReady] = useState(false);
  const header = useRef<HTMLElement>(null);
  useHeaderHeight(header);
  usePageArrival();
  useChangesLiveRefresh();

  function skipNavigation(event: MouseEvent<HTMLAnchorElement>) {
    event.preventDefault();
    const main = document.getElementById("main-content");
    main?.focus({ preventScroll: true });
    main?.scrollIntoView({ block: "start" });
  }

  useEffect(() => {
    document.title = documentTitle(location.pathname);
  }, [location.pathname]);

  // The saved theme is read once, when the shell mounts. Mantine hands back a new setter on every
  // render, so depending on it would read again each time and could put back a theme just replaced.
  const applyScheme = useRef(setColorScheme);
  applyScheme.current = setColorScheme;
  const savedScheme = useRef(savedSchemeRead());
  useEffect(() => {
    let active = true;
    void savedScheme.current.apply((saved) => { if (active) applyScheme.current(saved); })
      .catch(() => undefined)
      .finally(() => { if (active) setThemeReady(true); });
    return () => { active = false; };
  }, []);

  function changeTheme(event: ChangeEvent<HTMLSelectElement>) {
    const selected = event.currentTarget.value as ColorScheme;
    savedScheme.current.picked();
    setColorScheme(selected);
    void saveColorScheme(selected).catch(() => undefined);
  }

  return (
    <AppShell
      className="studio-frame studio-shell"
      header={{ height: 52 }}
      layout="alt"
      mode="static"
      navbar={{ width: 220, breakpoint: "sm" }}
      padding={0}
    >
      <a className="skip-link" href="#main-content" onClick={skipNavigation}>Skip navigation</a>
      <AppShell.Navbar aria-label="Studio" className="studio-navbar">
        <StudioNav />
      </AppShell.Navbar>
      <AppShell.Header className="studio-header" ref={header}>
        <div className="header-title">
          <Text className="header-page" component="span">{title}</Text>
          <Text className="header-context" component="span">
            <span className="version-label">Studio {version}</span>
            <span aria-hidden="true"> · </span>
            <span>Personal workspace / local</span>
          </Text>
        </div>
        <div className="workspace-tools">
          <code className="page-command">{command}</code>
          <LiveUpdateControls />
          <NativeSelect aria-label="Color theme" className="theme-picker" size="xs" disabled={!themeReady} value={colorScheme} onChange={changeTheme} data={[{ value: "auto", label: "System theme" }, { value: "light", label: "Light theme" }, { value: "dark", label: "Dark theme" }]} />
          <Button component={NavLink} size="compact-sm" to="/changes#drafts" variant="default">Drafts</Button>
        </div>
      </AppShell.Header>
      <AppShell.Main className="main-shell">
        <div className="main-content" id="main-content" tabIndex={-1}>
          <Text className="visually-hidden" component="span">Current page: {title}</Text>
          <Routes>
            <Route path="/home" element={<><FirstRunEntry /><HomePage /></>} />
            <Route path="/sessions" element={<SessionsPage />} />
            <Route path="/sessions/:session" element={<SessionDetailPage />} />
            <Route path="/harness/rules" element={<RulesPage />} />
            <Route path="/harness/stances" element={<StancesPage />} />
            <Route path="/harness/skills" element={<SkillsPage />} />
            <Route path="/harness/hooks" element={<HooksPage />} />
            <Route path="/harness/hooks/:hook" element={<HookDetailPage />} />
            <Route path="/harness/roles" element={<RolesPage />} />
            <Route path="/harness/workflows" element={<WorkflowsPage />} />
            <Route path="/harness/sources" element={<SourcesPage />} />
            <Route path="/harness/sources/modules" element={<LibraryPage />} />
            <Route path="/routines" element={<RoutinesPage />} />
            <Route path="/changes" element={<ChangesPage />} />
            <Route path="/evals" element={<EvalsPage />} />
            <Route path="/evals/runs/:runId" element={<RunDetailPage />} />
            <Route path="/evals/trends" element={<TrendsPage />} />
            <Route path="/baseline" element={<BaselinePage />} />
            {/* Old bookmarks and unknown routes: see OLD_PATHS in navigation.ts. */}
            <Route path="*" element={<OldPathFallback />} />
          </Routes>
        </div>
      </AppShell.Main>
      {/* Outside <main>, so the footer keeps its contentinfo landmark. */}
      <AppShell.Footer className="studio-footer"><Text size="xs">Local workspace · Evidence stays linked to its source</Text><Text size="xs">Model Citizen Studio {version}</Text></AppShell.Footer>
    </AppShell>
  );
}

export function StudioApp() {
  return <LiveUpdatesProvider><ToastProvider><StudioFrame /></ToastProvider></LiveUpdatesProvider>;
}
