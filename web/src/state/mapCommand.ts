import { useEffect, useRef, type RefObject } from "react";
import { create } from "zustand";
import type { MapHandle } from "@/components/MapView";

/**
 * What the top bar's search asks of the map: fly to a station, or fit a set of them. The search lives in the frame's top bar, outside the map region, so it cannot hold the map's handle;
 * it writes a command here and the map on the page runs it. `n` counts the commands, so the same station asked for twice is two commands.
 */
export type MapCommand =
  { n: number; kind: "fly"; to: [number, number] } | { n: number; kind: "fit"; box: [number, number, number, number] };

type Slim = {
  cmd: MapCommand | null;
  n: number;
  fly: (to: [number, number]) => void;
  fit: (box: [number, number, number, number]) => void;
};

export const useMapCommand = create<Slim>((set) => ({
  cmd: null,
  n: 0,
  fly: (to) => set((s) => ({ n: s.n + 1, cmd: { n: s.n + 1, kind: "fly", to } })),
  fit: (box) => set((s) => ({ n: s.n + 1, cmd: { n: s.n + 1, kind: "fit", box } })),
}));

/** Runs the commands written after this map mounted on its handle. */
export function useRunMapCommands(handle: RefObject<MapHandle | null>) {
  const cmd = useMapCommand((s) => s.cmd);
  const seen = useRef(useMapCommand.getState().n);
  useEffect(() => {
    if (!cmd || cmd.n <= seen.current) return;
    seen.current = cmd.n;
    if (cmd.kind === "fly") handle.current?.flyTo(cmd.to);
    else handle.current?.fitBounds(cmd.box);
  }, [cmd, handle]);
}
