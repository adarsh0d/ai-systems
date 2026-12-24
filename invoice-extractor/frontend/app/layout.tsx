import "./globals.css";
import type { ReactNode } from "react";

export const metadata = {
  title: "System 01 - Invoice Extractor",
  description: "Next.js + FastAPI structured-output invoice extraction",
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
