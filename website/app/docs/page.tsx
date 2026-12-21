import type { Metadata } from "next";
import { currentVersion } from "@/lib/docs";
import { VersionIndex } from "./_version-index";

export const metadata: Metadata = {
  title: "Documentation · agt",
  description: "The agt documentation, versioned by release: architecture, IPC protocol, broker, persistence, session API, agent SDK, TUI and deployment.",
};

export default function DocsPage() {
  return <VersionIndex version={currentVersion()} />;
}
