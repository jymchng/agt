import type { Metadata } from "next";
import { notFound } from "next/navigation";
import { currentVersion, getVersions, resolveVersion } from "@/lib/docs";
import { VersionIndex } from "../_version-index";

type Props = { params: Promise<{ version: string }> };

export function generateStaticParams() {
  return [...getVersions().map((version) => ({ version })), { version: "latest" }];
}

export async function generateMetadata({ params }: Props): Promise<Metadata> {
  const { version } = await params;
  const real = resolveVersion(version);
  if (!real) return { title: "Not found · agt docs" };
  return {
    title: `agt ${real} documentation`,
    description: `Every agt document at version ${real}${real === currentVersion() ? " (current)" : ""}.`,
  };
}

export default async function VersionPage({ params }: Props) {
  const { version } = await params;
  const real = resolveVersion(version);
  if (!real) notFound();
  return <VersionIndex version={real} />;
}
