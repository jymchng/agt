import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "agt — The interface can close. The agents keep running.",
  description:
    "A durable, multi-session coding-agent runtime with a Textual terminal control center. Built in Python 3.12+.",
  icons: { icon: "/brand/agt-mark.svg" },
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
