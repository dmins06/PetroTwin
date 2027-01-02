"use client";

import React from "react";

interface PetalSpec {
  id: number;
  left: string;
  size: number;
  duration: string;
  delay: string;
  color: string;
  hideOnMobile?: boolean;
}

const PETALS: PetalSpec[] = [
  { id: 1, left: "8%", size: 10, duration: "19s", delay: "0s", color: "#F5C542" },
  { id: 2, left: "24%", size: 8, duration: "23s", delay: "4s", color: "#F6B2C8", hideOnMobile: true },
  { id: 3, left: "46%", size: 9, duration: "21s", delay: "8s", color: "#F7D469" },
  { id: 4, left: "68%", size: 8, duration: "25s", delay: "2s", color: "#F5C542", hideOnMobile: true },
  { id: 5, left: "84%", size: 10, duration: "20s", delay: "6s", color: "#F6B2C8" },
  { id: 6, left: "93%", size: 7, duration: "24s", delay: "11s", color: "#F5C542", hideOnMobile: true },
];

/**
 * Restrained ambient drifting blossom petals for Tet 2027.
 * Pure CSS animation, pointer-events-none, automatically hidden under prefers-reduced-motion.
 */
export function TetAmbientPetals() {
  return (
    <div
      aria-hidden="true"
      className="pointer-events-none fixed inset-0 z-10 overflow-hidden select-none"
    >
      {PETALS.map((petal) => (
        <svg
          key={petal.id}
          viewBox="0 0 16 16"
          width={petal.size}
          height={petal.size}
          className={`tet-petal absolute -top-4 ${petal.hideOnMobile ? "hidden sm:block" : ""}`}
          style={
            {
              left: petal.left,
              "--petal-duration": petal.duration,
              "--petal-delay": petal.delay,
            } as React.CSSProperties
          }
        >
          <path
            d="M8 1 C11.5 3.2, 13.2 7.4, 11.4 11.6 C9.8 14.4, 6.2 14.4, 4.6 11.6 C2.8 7.4, 4.5 3.2, 8 1 Z"
            fill={petal.color}
            fillOpacity="0.72"
          />
        </svg>
      ))}
    </div>
  );
}
