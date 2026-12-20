export function dateLabel(value: string, zone?: string, withTime = false): string {
  return new Intl.DateTimeFormat(undefined, {
    timeZone: zone, dateStyle: "medium", ...(withTime && { timeStyle: "short" }),
  }).format(new Date(value));
}

export function sizeLabel(value: number): string {
  if (value < 1024) return `${value} B`;
  const mib = value >= 1024 ** 2;
  return `${new Intl.NumberFormat(undefined, { maximumFractionDigits: 1 }).format(value / (mib ? 1024 ** 2 : 1024))} ${mib ? "MiB" : "KiB"}`;
}
