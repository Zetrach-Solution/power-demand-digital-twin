export function makeFetchRetrying(
  attempts: number,
  budgetMs: number,
  io?: {
    fetch?: (url: string) => Promise<Response>;
    sleep?: (ms: number) => Promise<void>;
    random?: () => number;
    log?: (line: string) => void;
  },
): (url: string) => Promise<Response>;
