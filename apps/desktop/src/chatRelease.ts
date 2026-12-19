/** The engine runs its own set of helper programs for every chat it has loaded, and keeps them until Smara lets go of
 * that chat. These are the rules for letting go. */

/** False while closing the chat's helpers would cut something off: a command that is still running, a helper agent
 * still at work, or a question that still waits for the owner. */
export function nothingRunning(items: { status?: string }[], workersOutstanding: boolean, questions: number) {
  return !workersOutstanding && !questions && !items.some(item => item.status === "inProgress");
}

const pause = (ms: number) => new Promise<void>(resolve => setTimeout(resolve, ms));

/** The engine refuses to open a chat in the few seconds in which it is closing it, and asks to try again. Only that
 * refusal is retried: nothing was done, so asking again repeats no work. */
export async function whileClosing<T>(request: () => Promise<T>, wait: (ms: number) => Promise<void> = pause, tries = 15): Promise<T> {
  for (let attempt = 1; ; attempt += 1) {
    try { return await request(); }
    catch (reason) {
      if (attempt >= tries || !/is closing; retry/i.test(String(reason))) throw reason;
      await wait(1000);
    }
  }
}
