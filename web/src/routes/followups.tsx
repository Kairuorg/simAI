import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { AppShell } from "@/components/app-shell";
import { Button } from "@/components/ui/button";
import { Card, ErrorText } from "@/components/ui/field";
import { useI18n } from "@/i18n/i18n";
import type { MessageKey } from "@/i18n/tr";
import { api, gmailThreadUrl, type Followup } from "@/lib/api";

const STATUS: Record<Followup["status"], MessageKey> = {
  drafted: "followups.status.drafted",
  replied: "followups.status.replied",
  done: "followups.status.done",
  dismissed: "followups.status.dismissed",
};

function FollowupCard({ f }: { f: Followup }) {
  const { t, locale } = useI18n();
  const queryClient = useQueryClient();
  const [copied, setCopied] = useState(false);
  const update = useMutation({
    mutationFn: (status: "done" | "dismissed") => api.updateFollowup(f.id, status),
    onSettled: () => queryClient.invalidateQueries({ queryKey: ["followups"] }),
  });
  const fmt = new Intl.DateTimeFormat(locale, { dateStyle: "medium" });
  const gmail = gmailThreadUrl(f.thread_id);
  const open = f.status === "drafted" || f.status === "replied";
  const copy = async () => {
    await navigator.clipboard.writeText(`${f.draft_subject ?? ""}\n\n${f.draft_body ?? ""}`);
    setCopied(true);
  };

  return (
    <li aria-label={f.subject}>
      <Card>
        <div className="space-y-3">
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div>
              <p className="font-medium">{f.subject}</p>
              <p className="text-xs text-muted">
                {t("followups.sentTo", {
                  recipient: f.recipient,
                  date: fmt.format(new Date(f.sent_at)),
                })}
              </p>
            </div>
            <span
              className={f.status === "replied" ? "text-sm text-accent" : "text-sm text-muted"}
              data-testid="followup-status"
            >
              {t(STATUS[f.status])}
            </span>
          </div>
          {f.draft_body ? (
            <div className="space-y-1 rounded-md border border-border p-3">
              <p className="text-sm font-medium">{f.draft_subject}</p>
              {/* Plain text only: drafts are never rendered as HTML. */}
              <p className="whitespace-pre-wrap text-sm" data-testid="followup-draft">
                {f.draft_body}
              </p>
              <p className="text-xs text-muted">
                {t(
                  f.draft_source === "model"
                    ? "followups.source.model"
                    : "followups.source.template",
                )}
              </p>
            </div>
          ) : null}
          {open ? (
            <div className="flex flex-wrap gap-2">
              {f.draft_body ? (
                <Button variant="outline" onClick={() => void copy()}>
                  {copied ? t("followups.copied") : t("followups.copy")}
                </Button>
              ) : null}
              {gmail ? (
                <a
                  className="inline-flex h-10 items-center rounded-md border border-border px-4 text-sm"
                  href={gmail}
                  target="_blank"
                  rel="noopener noreferrer"
                >
                  {t("followups.openGmail")}
                </a>
              ) : null}
              <Button onClick={() => update.mutate("done")} disabled={update.isPending}>
                {t("followups.done")}
              </Button>
              <Button
                variant="ghost"
                onClick={() => update.mutate("dismissed")}
                disabled={update.isPending}
              >
                {t("followups.dismiss")}
              </Button>
            </div>
          ) : null}
          {update.error ? <ErrorText>{t("common.unexpectedError")}</ErrorText> : null}
        </div>
      </Card>
    </li>
  );
}

export function FollowupsPage() {
  const { t } = useI18n();
  const [closed, setClosed] = useState(false);
  // Not suspense: toggling "closed" keeps the page (and the checkbox) while it loads.
  const { data, isError } = useQuery({
    queryKey: ["followups", closed],
    queryFn: () => api.followups(closed),
    placeholderData: keepPreviousData,
  });
  return (
    <AppShell>
      <div className="space-y-6">
        <div>
          <h1 className="text-2xl font-semibold">{t("followups.title")}</h1>
          <p className="text-sm text-muted">{t("followups.intro")}</p>
        </div>
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" checked={closed} onChange={(e) => setClosed(e.target.checked)} />
          {t("followups.showClosed")}
        </label>
        {isError ? <ErrorText>{t("common.unexpectedError")}</ErrorText> : null}
        {!data ? (
          <p className="text-sm text-muted">{t("common.loading")}</p>
        ) : data.length === 0 ? (
          <Card>
            <p className="text-sm text-muted">{t("followups.empty")}</p>
          </Card>
        ) : (
          <ul className="space-y-4">
            {data.map((f) => (
              <FollowupCard key={f.id} f={f} />
            ))}
          </ul>
        )}
      </div>
    </AppShell>
  );
}
