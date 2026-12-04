import { redirect } from "next/navigation";

// The table now lives on the dashboard; old links keep working.
export default function TransactionsPage() {
  redirect("/dashboard");
}
