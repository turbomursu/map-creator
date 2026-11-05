import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { ArchiveWorkspace } from "./ArchiveWorkspace";
import "maplibre-gl/dist/maplibre-gl.css";
import "./style.css";

createRoot(document.getElementById("root")!).render(<StrictMode><ArchiveWorkspace /></StrictMode>);
