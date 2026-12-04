import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter } from "react-router-dom";
import App from "./App.jsx";
import { CompareProvider } from "./compare.jsx";
import { FavoritesProvider } from "./favorites.jsx";
import { AuthProvider } from "./auth.jsx";
import "./styles.css";

createRoot(document.getElementById("root")).render(
  <StrictMode>
    <BrowserRouter>
      <AuthProvider>
        <CompareProvider>
          <FavoritesProvider>
            <App />
          </FavoritesProvider>
        </CompareProvider>
      </AuthProvider>
    </BrowserRouter>
  </StrictMode>
);
