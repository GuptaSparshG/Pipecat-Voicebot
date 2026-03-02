export function getPort(): number {
  return parseInt(process.env.SERVER_PORT ?? "7860", 10);
}
