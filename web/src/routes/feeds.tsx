import { useMutation, useQuery, useQueryClient, useSuspenseQuery } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { AppShell } from "@/components/app-shell";
import { Button } from "@/components/ui/button";
import { Card, ErrorText, Field, Input, Select } from "@/components/ui/field";
import { useI18n } from "@/i18n/i18n";
import type { MessageKey } from "@/i18n/tr";
import {
  api,
  ApiError,
  FEED_ITEM_EVENT,
  safeHttpLink,
  type Automation,
  type Feed,
} from "@/lib/api";

const INTERVALS = [15, 30, 60, 180, 720, 1440] as const;
const INTERVAL_LABEL: Record<(typeof INTERVALS)[number], MessageKey> = {
  15: "feeds.interval.15",
  30: "feeds.interval.30",
  60: "feeds.interval.60",
  180: "feeds.interval.180",
  720: "feeds.interval.720",
  1440: "feeds.interval.1440",
};

const ERRORS: Record<string, MessageKey> = {
  invalid_url: "feeds.error.invalid_url",
  scheme_not_allowed: "feeds.error.scheme_not_allowed",
  blocked_address: "feeds.error.blocked_address",
  dns_failed: "feeds.error.dns_failed",
  timeout: "feeds.error.timeout",
  connect_failed: "feeds.error.connect_failed",
  too_large: "feeds.error.too_large",
  too_many_redirects: "feeds.error.too_many_redirects",
  unexpected_content_type: "feeds.error.unexpected_content_type",
  not_a_feed: "feeds.error.not_a_feed",
  duplicate: "feeds.error.duplicate",
  too_many_feeds: "feeds.error.too_many_feeds",
  feed_unreachable: "feeds.error.feed_unreachable",
};

function useErrorText() {
  const { t } = useI18n();
  return (code: string | null | undefined): string => {
    if (!code) return t("common.unexpectedError");
    if (code.startsWith("http_")) return t("feeds.error.http", { status: code.slice(5) });
    const key = ERRORS[code];
    return key ? t(key) : t("common.unexpectedError");
  };
}

/** Keyword alerts are ordinary automations on the feed-item event. */
function alertsFor(automations: Automation[], feedId: string): { id: string; keyword: string }[] {
  const out: { id: string; keyword: string }[] = [];
  for (const a of automations) {
    if (a.event_type !== FEED_ITEM_EVENT) continue;
    const forFeed = a.conditions.some(
      (c) => c.path === "feed_id" && c.op === "eq" && c.value === feedId,
    );
    const keyword = a.conditions.find((c) => c.path === "title" && c.op === "contains");
    if (forFeed && keyword && typeof keyword.value === "string") {
      out.push({ id: a.id, keyword: keyword.value });
    }
  }
  return out;
}

function Alerts({ feed }: { feed: Feed }) {
  const { t } = useI18n();
  const queryClient = useQueryClient();
  const [keyword, setKeyword] = useState("");
  const { data: automations } = useQuery({ queryKey: ["automations"], queryFn: api.automations });
  const refresh = () => queryClient.invalidateQueries({ queryKey: ["automations"] });
  const add = useMutation({
    mutationFn: (word: string) =>
      api.createAutomation({
        name: `${feed.title}: ${word}`.slice(0, 120),
        event_type: FEED_ITEM_EVENT,
        conditions: [
          { path: "feed_id", op: "eq", value: feed.id },
          { path: "title", op: "contains", value: word },
        ],
        action: { kind: "notify", title: "{{feed_title}}: {{title}}", body: "{{summary}}" },
        max_per_day: 20,
      }),
    onSuccess: async () => {
      setKeyword("");
      await refresh();
    },
  });
  const remove = useMutation({ mutationFn: api.deleteAutomation, onSettled: refresh });
  const alerts = automations ? alertsFor(automations, feed.id) : [];
  const onSubmit = (e: FormEvent) => {
    e.preventDefault();
    if (keyword.trim()) add.mutate(keyword.trim());
  };
  const inputId = `feed-alert-${feed.id}`;
  return (
    <div className="space-y-2 rounded-md border border-border p-3">
      <p className="text-xs text-muted">{t("feeds.alertHint")}</p>
      {alerts.length > 0 ? (
        <ul className="flex flex-wrap gap-2" aria-label={t("feeds.alerts")}>
          {alerts.map((a) => (
            <li
              key={a.id}
              className="flex items-center gap-1 rounded-full border border-border px-2 py-0.5 text-xs"
            >
              {a.keyword}
              <button
                type="button"
                className="text-muted hover:text-text"
                aria-label={t("feeds.alertRemove", { keyword: a.keyword })}
                onClick={() => remove.mutate(a.id)}
              >
                ×
              </button>
            </li>
          ))}
        </ul>
      ) : null}
      <form className="flex flex-wrap items-end gap-2" onSubmit={onSubmit}>
        <label htmlFor={inputId} className="sr-only">
          {t("feeds.alertKeyword")}
        </label>
        <Input
          id={inputId}
          className="h-8 w-48"
          placeholder={t("feeds.alertKeyword")}
          value={keyword}
          maxLength={60}
          onChange={(e) => setKeyword(e.target.value)}
        />
        <Button type="submit" variant="outline" className="h-8 px-3" disabled={add.isPending}>
          {t("feeds.alertAdd")}
        </Button>
      </form>
      {add.error ? <ErrorText>{t("common.unexpectedError")}</ErrorText> : null}
    </div>
  );
}

function FeedRow({ feed }: { feed: Feed }) {
  const { t, locale } = useI18n();
  const errorText = useErrorText();
  const queryClient = useQueryClient();
  const [queued, setQueued] = useState(false);
  const refreshAll = async () => {
    await queryClient.invalidateQueries({ queryKey: ["feeds"] });
  };
  const refresh = useMutation({
    mutationFn: () => api.refreshFeed(feed.id),
    onSuccess: () => setQueued(true),
  });
  const pause = useMutation({
    mutationFn: (paused: boolean) => api.updateFeed(feed.id, { paused }),
    onSettled: refreshAll,
  });
  const remove = useMutation({
    mutationFn: () => api.deleteFeed(feed.id),
    onSettled: async () => {
      await refreshAll();
      await queryClient.invalidateQueries({ queryKey: ["automations"] });
    },
  });
  const site = safeHttpLink(feed.site_link);
  const checked = feed.last_polled_at
    ? t("feeds.lastChecked", {
        when: new Intl.DateTimeFormat(locale, { dateStyle: "short", timeStyle: "short" }).format(
          new Date(feed.last_polled_at),
        ),
      })
    : t("feeds.never");
  return (
    <li className="space-y-3 py-4" aria-label={feed.title}>
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <p className="font-medium">
            {site ? (
              <a href={site} target="_blank" rel="noopener noreferrer" className="hover:underline">
                {feed.title}
              </a>
            ) : (
              feed.title
            )}
          </p>
          <p className="break-all text-xs text-muted">{feed.url}</p>
          <p className="text-xs text-muted" data-testid="feed-status">
            {t("feeds.itemCount", { count: String(feed.items) })} · {checked}
            {feed.status === "paused" ? ` · ${t("feeds.paused")}` : null}
          </p>
          {feed.status === "error" ? (
            <p className="text-xs text-danger">{errorText(feed.last_error)}</p>
          ) : null}
          {queued ? (
            <p role="status" className="text-xs text-muted">
              {t("feeds.refreshQueued")}
            </p>
          ) : null}
        </div>
        <div className="flex flex-wrap gap-2">
          {feed.status !== "paused" ? (
            <Button
              variant="outline"
              className="h-8 px-3"
              onClick={() => refresh.mutate()}
              disabled={refresh.isPending}
            >
              {t("feeds.refresh")}
            </Button>
          ) : null}
          <Button
            variant="ghost"
            className="h-8 px-3"
            onClick={() => pause.mutate(feed.status !== "paused")}
          >
            {feed.status === "paused" ? t("feeds.resume") : t("feeds.pause")}
          </Button>
          <Button variant="ghost" className="h-8 px-3" onClick={() => remove.mutate()}>
            {t("feeds.remove")}
          </Button>
        </div>
      </div>
      <Alerts feed={feed} />
    </li>
  );
}

function AddFeed() {
  const { t } = useI18n();
  const errorText = useErrorText();
  const queryClient = useQueryClient();
  const [url, setUrl] = useState("");
  const [every, setEvery] = useState<number>(60);
  const add = useMutation({
    mutationFn: () => api.addFeed(url.trim(), every),
    onSuccess: async () => {
      setUrl("");
      await queryClient.invalidateQueries({ queryKey: ["feeds"] });
    },
  });
  const onSubmit = (e: FormEvent) => {
    e.preventDefault();
    add.mutate();
  };
  const code = add.error instanceof ApiError ? add.error.code : null;
  return (
    <Card>
      <h2 className="mb-4 font-semibold">{t("feeds.add")}</h2>
      <form className="space-y-4" onSubmit={onSubmit}>
        <Field label={t("feeds.url")} hint={t("feeds.urlHint")} htmlFor="feed-url">
          <Input
            id="feed-url"
            type="url"
            inputMode="url"
            value={url}
            maxLength={2048}
            required
            placeholder="https://"
            onChange={(e) => setUrl(e.target.value)}
          />
        </Field>
        <Field label={t("feeds.interval")} htmlFor="feed-interval">
          <Select
            id="feed-interval"
            value={String(every)}
            onChange={(e) => setEvery(Number(e.target.value))}
          >
            {INTERVALS.map((n) => (
              <option key={n} value={n}>
                {t(INTERVAL_LABEL[n])}
              </option>
            ))}
          </Select>
        </Field>
        {add.error ? <ErrorText>{errorText(code)}</ErrorText> : null}
        <Button type="submit" disabled={add.isPending}>
          {add.isPending ? t("feeds.adding") : t("feeds.submit")}
        </Button>
      </form>
    </Card>
  );
}

function RecentItems() {
  const { t, locale } = useI18n();
  const [query, setQuery] = useState("");
  const { data } = useQuery({
    queryKey: ["feeds", "items", query],
    queryFn: () => api.feedItems(query ? { q: query } : {}),
  });
  const fmt = new Intl.DateTimeFormat(locale, { dateStyle: "medium", timeStyle: "short" });
  return (
    <Card>
      <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
        <h2 className="font-semibold">{t("feeds.recent")}</h2>
        <Input
          className="h-8 w-56"
          type="search"
          aria-label={t("feeds.search")}
          placeholder={t("feeds.search")}
          value={query}
          maxLength={100}
          onChange={(e) => setQuery(e.target.value)}
        />
      </div>
      {!data ? (
        <p className="text-sm text-muted">{t("common.loading")}</p>
      ) : data.length === 0 ? (
        <p className="text-sm text-muted">{t("feeds.noItems")}</p>
      ) : (
        <ul className="divide-y divide-border" aria-label={t("feeds.recent")}>
          {data.map((item) => {
            const link = safeHttpLink(item.link);
            return (
              <li key={item.id} className="space-y-1 py-3">
                <p className="text-sm font-medium">
                  {link ? (
                    <a
                      href={link}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="hover:underline"
                    >
                      {item.title || link}
                    </a>
                  ) : (
                    item.title
                  )}
                </p>
                <p className="text-xs text-muted">
                  {item.feed_title}
                  {item.published_at ? ` · ${fmt.format(new Date(item.published_at))}` : null}
                </p>
                {item.summary ? <p className="text-sm text-muted">{item.summary}</p> : null}
              </li>
            );
          })}
        </ul>
      )}
    </Card>
  );
}

export function FeedsPage() {
  const { t } = useI18n();
  const { data } = useSuspenseQuery({ queryKey: ["feeds"], queryFn: api.feeds });
  return (
    <AppShell>
      <div className="space-y-6">
        <div>
          <h1 className="text-2xl font-semibold">{t("feeds.title")}</h1>
          <p className="text-sm text-muted">{t("feeds.intro")}</p>
        </div>
        <Card>
          {data.length === 0 ? (
            <p className="text-sm text-muted">{t("feeds.empty")}</p>
          ) : (
            <ul className="divide-y divide-border" aria-label={t("feeds.list")}>
              {data.map((f) => (
                <FeedRow key={f.id} feed={f} />
              ))}
            </ul>
          )}
        </Card>
        <AddFeed />
        <RecentItems />
      </div>
    </AppShell>
  );
}
