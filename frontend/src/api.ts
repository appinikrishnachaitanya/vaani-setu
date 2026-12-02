export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`/api${path}`, init);
  if (!response.ok) {
    const error: unknown = await response
      .json()
      .catch(() => ({ detail: response.statusText }));
    throw new Error(
      typeof error === "object" && error !== null && "detail" in error
        ? JSON.stringify(error.detail)
        : "Request failed",
    );
  }
  return response.json() as Promise<T>;
}
export const json = (body: unknown, method = "POST"): RequestInit => ({
  method,
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
});
export const inr = (value: string | number) =>
  new Intl.NumberFormat("en-IN", {
    style: "currency",
    currency: "INR",
    maximumFractionDigits: 2,
  }).format(Number(value));
export function imageForm(demo: boolean, file?: File): FormData {
  const form = new FormData();
  form.append("use_demo", String(demo));
  if (file) form.append("file", file);
  return form;
}
