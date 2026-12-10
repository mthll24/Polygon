import { useId } from "react";
import { roundedFlatHexPath } from "./honeyHex";

const BRAND_HEX_SIZE = 30;
const BRAND_HEX_FLAT = 22;
const BRAND_HEX_CORNER = 3.2;
const BRAND_HEX_STROKE = 2.4;
const BRAND_HEX_PATH = roundedFlatHexPath(0, 0, BRAND_HEX_FLAT, BRAND_HEX_CORNER);

export function BrandHex() {
  const maskId = `brand-hex-${useId().replaceAll(":", "")}`;
  const mask = `url(#${maskId})`;
  const layerStyle = { maskImage: mask, WebkitMaskImage: mask };
  const center = BRAND_HEX_SIZE / 2;
  return (
    <span className="brand-hex" aria-hidden="true">
      <svg className="brand-hex-defs" aria-hidden="true">
        <mask
          id={maskId}
          maskUnits="userSpaceOnUse"
          maskContentUnits="userSpaceOnUse"
          x="0"
          y="0"
          width={BRAND_HEX_SIZE}
          height={BRAND_HEX_SIZE}
        >
          <path
            transform={`translate(${center} ${center})`}
            d={BRAND_HEX_PATH}
            fill="none"
            stroke="white"
            strokeWidth={BRAND_HEX_STROKE}
            strokeLinejoin="round"
          />
        </mask>
      </svg>
      <span className="brand-hex-layer brand-hex-aura" style={layerStyle}>
        <span className="honey-glow-spin" />
      </span>
      <span className="brand-hex-layer brand-hex-bloom" style={layerStyle}>
        <span className="honey-glow-spin" />
      </span>
      <span className="brand-hex-layer brand-hex-core" style={layerStyle}>
        <span className="honey-glow-spin" />
      </span>
    </span>
  );
}
