import { Typography } from "@nous-research/ui/ui/components/typography/index";
import type { StatusResponse } from "@/lib/api";
import { cn } from "@/lib/utils";
import { useI18n } from "@/i18n";
import { PluginSlot } from "@/plugins";

export function SidebarFooter({ status }: SidebarFooterProps) {
  const { t } = useI18n();
  const build = status?.fork_build;
  const version = status?.version != null ? `v${status.version}` : "—";

  return (
    <div
      className={cn(
        "flex shrink-0 flex-wrap items-center justify-between gap-2",
        "px-5 py-2.5",
        "border-t border-current/10",
      )}
    >
      <PluginSlot
        name="footer-left"
        fallback={
          build ? (
            <details className="min-w-0 font-mono-ui text-xs tabular-nums text-text-tertiary open:w-full">
              <summary className="cursor-pointer">{version}</summary>
              <div className="mt-1 break-all">{build.version}</div>
              <div>{build.date} UTC</div>
            </details>
          ) : (
            <Typography className="font-mono-ui text-xs tabular-nums tracking-[0.08em] text-text-tertiary lowercase">
              {version}
            </Typography>
          )
        }
      />

      <PluginSlot
        name="footer-right"
        fallback={
          <a
            href={build ? "https://github.com/geeknik/hermes-agent" : "https://nousresearch.com"}
            target="_blank"
            rel="noopener noreferrer"
            className={cn(
              "font-sans text-display text-xs tracking-[0.12em] text-midground",
              "inline-flex items-center min-h-[24px]",
              "transition-opacity hover:opacity-90",
              "focus-visible:rounded-sm focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-midground/40",
            )}
          >
            {build ? "geeknik Edition" : t.app.footer.org}
          </a>
        }
      />
    </div>
  );
}

interface SidebarFooterProps {
  status: StatusResponse | null;
}
