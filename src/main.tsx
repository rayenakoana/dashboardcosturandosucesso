import "./auth/csPasswordLinkV7"; // CS Dash V7: capturar link antes do Auth
import { createRoot } from "react-dom/client";
import App from "./App.tsx";
import "./index.css";

createRoot(document.getElementById("root")!).render(<App />);
