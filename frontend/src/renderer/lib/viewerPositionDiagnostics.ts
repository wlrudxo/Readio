type ViewerPositionPayload = Record<string, unknown>;

type ViewerPositionLogger = {
  error: (event: string, payload?: ViewerPositionPayload) => void;
  warn: (event: string, payload?: ViewerPositionPayload) => void;
};

export function createViewerPositionLogger(
  getContext: () => ViewerPositionPayload,
): ViewerPositionLogger {
  function buildPayload(payload: ViewerPositionPayload = {}) {
    return {
      ...getContext(),
      ...payload,
    };
  }

  return {
    error: (event, payload) => {
      console.error("[viewer-position-contract]", event, buildPayload(payload));
    },
    warn: (event, payload) => {
      console.warn("[viewer-position-contract]", event, buildPayload(payload));
    },
  };
}
