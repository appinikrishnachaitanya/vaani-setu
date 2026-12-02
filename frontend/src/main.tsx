import ReactDOM from "react-dom/client";
import { AccessGate } from "./AccessGate";
import { VendorPortal } from "./VendorPortal";
import "./styles.css";
ReactDOM.createRoot(document.getElementById("root")!).render(
  location.pathname === "/vendor" ? <VendorPortal /> : <AccessGate />,
);
