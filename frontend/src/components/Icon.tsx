const paths = {
  plus: "M12 5v14M5 12h14",
  minus: "M5 12h14",
  check: "m5 12 4 4L19 6",
  right: "M4 12h15m-6-6 6 6-6 6",
  next: "m9 6 6 6-6 6",
  back: "M20 12H5m6-6-6 6 6 6",
  down: "m6 9 6 6 6-6",
  monitor: "M4 4h16q2 0 2 2v10q0 2-2 2H4q-2 0-2-2V6q0-2 2-2M8 21h8m-4-3v3",
  mouse: "M5 9a7 7 0 1 1 14 0v6a7 7 0 1 1-14 0zM12 6v3",
  layers: "m12 2 10 5-10 5L2 7zM2 12l10 5 10-5M2 17l10 5 10-5",
  file: "M14 2H6q-2 0-2 2v16q0 2 2 2h12q2 0 2-2V8zM14 2v6h6M8 12h8M8 16h6",
  pen: "M12 4H5q-2 0-2 2v13q0 2 2 2h13q2 0 2-2v-7M10 14l1-4 8-8 3 3-8 8z",
  guide: "M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0ZM16 8l-2.2 5.8L8 16l2.2-5.8Z",
  shield: "M12 2 3.5 5.5V11q.2 7 8.5 11 8.3-4 8.5-11V5.5zM8.5 12l2.3 2.3 4.7-5",
  user: "M16 8a4 4 0 1 1-8 0 4 4 0 1 1 8 0ZM4 21v-1a8 6 0 1 1 16 0v1",
  flow: "M5 3h4v4H5zM15 17h4v4h-4zM9 5h6q2 0 2 2v3q0 2-2 2H9q-2 0-2 2v3q0 2 2 2h6",
  menu: "M3 6h18M3 12h18M3 18h18",
  close: "M6 6l12 12M6 18 18 6",
  info: "M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0ZM12 16v-4h-1m1-4h.1",
  circle: "M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0Zm-13 0 3 3 5-6",
  building: "M3 21h18M5 21V4q0-1 1-1h10q1 0 1 1v17M17 10h4v11M9 7h.5M13 7h.5M9 11h.5M13 11h.5M9 15h.5M13 15h.5",
  time: "M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0ZM12 7v5l3 2",
  policy: "M12 6Q9 3 2 4v15q6-1 10 2 4-3 10-2V4q-7-1-10 2v15",
  wallet: "M19 8V5q0-2-2-1L5 6q-2 0-2 2v10q0 2 2 2h14q2 0 2-2v-8q0-2-2-2H4M21 12h-5a2 2 0 1 0 0 4h5",
  rows: "M8 6h13M8 12h13M8 18h13M3 6h.5M3 12h.5M3 18h.5",
  inbox: "M3 13 6.5 4h11L21 13v6q0 1-1 1H4q-1 0-1-1zM3 13h5l2 3h4l2-3h5",
};

export type IconName = keyof typeof paths;

export function Icon({ name, size = 18 }: { name: IconName; size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor"
         strokeLinecap="round" strokeLinejoin="round" strokeWidth="1.75" aria-hidden="true">
      <path d={paths[name]} />
    </svg>
  );
}

export function Mark({ size = 29 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 36 34" fill="currentColor" aria-hidden="true">
      <path d="M1 31 15 3q.6-1.2 2-1.2h5.3l-14.6 29.3Z"/>
      <path d="M12.2 31.1 24.5 6.5 35.7 31h-7.6l-3.9-9H23l-4.4 9.1Z"/>
      <path opacity=".55" d="m17.1 21.2 7.4-14.7 3.3 7.1L23 22z"/>
    </svg>
  );
}
