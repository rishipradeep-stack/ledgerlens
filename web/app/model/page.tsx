import type { Metadata } from "next";
import ModelPage from "@/components/model/ModelPage";

export const metadata: Metadata = { title: "Model · LedgerLens" };

export default function Page() {
  return <ModelPage />;
}
