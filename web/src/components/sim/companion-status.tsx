import { useQuery } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { SimCharacter } from "@/components/sim/sim-character";
import { useCompanion, type CompanionValue } from "@/features/companion/companion-provider";
import { useI18n } from "@/i18n/i18n";
import { api } from "@/lib/api";
import { cn } from "@/lib/cn";

/** The character in the header: state at a glance, a panel with counts, and bubbles. */
export function CompanionStatus() {
  const companion = useCompanion();
  const { t } = useI18n();
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    const onClick = (e: MouseEvent) => {
      if (root.current && !root.current.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("keydown", onKey);
    document.addEventListener("mousedown", onClick);
    return () => {
      document.removeEventListener("keydown", onKey);
      document.removeEventListener("mousedown", onClick);
    };
  }, [open]);
  if (!companion?.enabled) return null;
  const status = t("companion.status", { name: companion.assistantName, state: companion.label });
  return (
    <div ref={root} className="relative">
      <button
        type="button"
        aria-expanded={open}
        aria-controls="companion-panel"
        aria-label={status}
        title={status}
        data-testid="companion-status"
        data-state={companion.state}
        onClick={() => setOpen((v) => !v)}
        className="flex h-10 items-center gap-2 rounded-md px-1.5 text-sm text-muted hover:bg-border/40 hover:text-text"
      >
        <SimCharacter
          state={companion.state}
          character={companion.character}
          still={companion.still}
          size={32}
        />
        <span className="hidden sm:inline" aria-hidden="true">
          {companion.label}
        </span>
      </button>
      {open ? <CompanionPanel companion={companion} onClose={() => setOpen(false)} /> : null}
      {!open ? <SpeechBubble companion={companion} /> : null}
    </div>
  );
}

function CompanionPanel({
  companion,
  onClose,
}: {
  companion: CompanionValue;
  onClose: () => void;
}) {
  const { t } = useI18n();
  const p = companion.presence;
  const { data: snapshot } = useQuery({
    queryKey: ["companion", "snapshot"],
    queryFn: api.companionSnapshot,
    enabled: (p?.approvals ?? 0) > 0,
  });
  const go = (link: string) => {
    onClose();
    companion.open(link);
  };
  const disconnected =
    companion.connection === "offline" || companion.connection === "reconnecting";
  return (
    <div
      id="companion-panel"
      role="dialog"
      aria-label={t("companion.panel.title")}
      className="absolute right-0 top-12 z-40 w-72 space-y-3 rounded-lg border border-border bg-surface p-4 text-sm shadow-lg"
    >
      <div className="flex items-center gap-3">
        <SimCharacter
          state={companion.state}
          character={companion.character}
          still={companion.still}
          size={48}
        />
        <div>
          <p className="text-xs uppercase tracking-wide text-muted">{t("companion.panel.title")}</p>
          <p className="font-medium" data-testid="companion-label">
            {companion.label}
          </p>
        </div>
      </div>
      {disconnected ? <p className="text-muted">{t("companion.panel.offline")}</p> : null}
      {p?.paused ? <p>{t("companion.panel.paused")}</p> : null}
      {p && !disconnected ? (
        <ul className="space-y-2">
          {p.approvals > 0 ? (
            <li>
              <p>{t("companion.panel.approvals", { count: String(p.approvals) })}</p>
              <ul className="mt-1 space-y-1">
                {(snapshot?.approvals ?? []).map((a) => (
                  <li key={a.approval_id ?? a.workflow_run_id}>
                    <button
                      type="button"
                      className="text-accent underline"
                      onClick={() => go(a.link)}
                    >
                      {t("companion.panel.open")}: {a.tool_name ?? t("companion.bubble.approval")}
                    </button>
                  </li>
                ))}
              </ul>
            </li>
          ) : null}
          {p.active > 0 ? (
            <li>{t("companion.panel.active", { count: String(p.active) })}</li>
          ) : null}
          {p.failed > 0 ? (
            <li className="space-y-1">
              <p>{t("companion.panel.failed", { count: String(p.failed) })}</p>
              <div className="flex gap-3">
                <button
                  type="button"
                  className="text-accent underline"
                  onClick={() => go("/activity")}
                >
                  {t("companion.panel.activity")}
                </button>
                <button
                  type="button"
                  className="text-accent underline"
                  onClick={companion.markSeen}
                >
                  {t("companion.panel.seen")}
                </button>
              </div>
            </li>
          ) : null}
          {p.approvals === 0 && p.active === 0 && p.failed === 0 ? (
            <li className="text-muted">{t("companion.panel.nothing")}</li>
          ) : null}
        </ul>
      ) : null}
    </div>
  );
}

export function SpeechBubble({
  companion,
  className,
}: {
  companion: CompanionValue;
  className?: string;
}) {
  const { t } = useI18n();
  const bubble = companion.bubble;
  return (
    <div aria-live="polite" aria-label={t("companion.bubble.region")}>
      {bubble ? (
        <div
          data-testid="companion-bubble"
          data-kind={bubble.kind}
          className={cn(
            "absolute right-0 top-12 z-30 flex w-64 items-start gap-2 rounded-lg border border-border bg-surface p-3 text-sm shadow-lg",
            className,
          )}
        >
          <button
            type="button"
            className="flex-1 text-left hover:underline"
            onClick={companion.openBubble}
          >
            {"raw" in bubble.text ? bubble.text.raw : t(bubble.text.key, bubble.text.vars)}
            {bubble.more > 0 ? (
              <span className="ml-1 text-xs text-muted">
                {t("companion.bubble.more", { count: String(bubble.more) })}
              </span>
            ) : null}
          </button>
          <button
            type="button"
            aria-label={t("companion.bubble.close")}
            className="text-muted hover:text-text"
            onClick={companion.dismissBubble}
          >
            ×
          </button>
        </div>
      ) : null}
    </div>
  );
}
