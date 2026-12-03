export function dueLabel(value) {
  if (!value) return "Срок не задан";
  const [year, month, day] = value.slice(0, 10).split("-");
  return day + "." + month + "." + year + ", " + value.slice(11, 16);
}
