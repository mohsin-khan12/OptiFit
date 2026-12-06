// The saved frames page (/saved), with the price check at UAE retailers.
import { useEffect } from "react";
import { Link, useNavigate } from "react-router-dom";
import { useCompare } from "../compare.jsx";
import { ProductCard } from "../components/bits.jsx";
import PriceCheck from "../components/PriceCheck.jsx";
import { useFavorites } from "../favorites.jsx";

export default function Saved() {
  const { items, max, refresh } = useFavorites();
  const compare = useCompare();
  const navigate = useNavigate();
  useEffect(() => {
    refresh();
  }, [refresh]);

  const compareAll = () => {
    compare.set(items);
    navigate(`/compare?ids=${items.map((p) => p.id).join(",")}`);
  };

  return (
    <section className="band">
      <div className="wrap">
        <div className="rhead">
          <div>
            <h1 className="h1-sm">Saved frames</h1>
            <p className="mute">
              {items.length} of {max} saved. No account needed: they are kept for this browser.
            </p>
          </div>
          {items.length >= 2 && (
            <button className="btn s" onClick={compareAll}>Compare all {items.length}</button>
          )}
        </div>
        {items.length === 0 ? (
          <div className="empty">
            Nothing saved yet. Press the heart on any frame to keep it here.{" "}
            <Link to="/frames">Browse frames</Link>.
          </div>
        ) : (
          <>
            <div className="grid">{items.map((p) => <ProductCard key={p.id} p={p} />)}</div>
            <PriceCheck count={items.length} />
          </>
        )}
      </div>
    </section>
  );
}
