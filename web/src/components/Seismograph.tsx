import React, { useState } from 'react';
import { MonthlyPoint } from '../types';

interface SeismographProps {
  data: MonthlyPoint[];
  showNoise: boolean;
  height?: number;
  interactive?: boolean;
  onSelectMonth?: (month: string) => void;
}

export const Seismograph: React.FC<SeismographProps> = ({
  data,
  showNoise,
  height = 84,
  interactive = true,
  onSelectMonth,
}) => {
  const [hoveredIdx, setHoveredIdx] = useState<number | null>(null);

  const width = 480;
  const padLeft = 8;
  const padRight = 8;
  const padTop = 10;
  const padBottom = 18;
  const plotW = width - padLeft - padRight;
  const plotH = height - padTop - padBottom;
  const baselineY = padTop + plotH;

  const step = data.length > 1 ? plotW / (data.length - 1) : plotW;

  const getX = (i: number) => padLeft + i * step;
  const getY = (val: number) => baselineY - (Math.min(100, Math.max(0, val)) / 100) * plotH;

  // Build crisp seismograph trace path (flat baseline between events, sharp peaks on active months)
  const linePoints = data
    .map((pt, i) => `${getX(i).toFixed(1)},${getY(pt.turbulence).toFixed(1)}`)
    .join(' ');

  const areaPath =
    data.length > 0
      ? `M ${getX(0).toFixed(1)},${baselineY} ` +
        data.map((pt, i) => `L ${getX(i).toFixed(1)},${getY(pt.turbulence).toFixed(1)}`).join(' ') +
        ` L ${getX(data.length - 1).toFixed(1)},${baselineY} Z`
      : '';

  const hovered = hoveredIdx !== null ? data[hoveredIdx] : null;

  // Find Jan markers for clean year labels
  const yearTicks = data
    .map((pt, idx) => ({ month: pt.month, idx }))
    .filter((t) => t.month.endsWith('-01'));

  return (
    <div
      className="seismo-wrap"
      onMouseLeave={() => setHoveredIdx(null)}
    >
      {hovered && (
        <div className="seismo-tooltip">
          {hovered.month} · Score {hovered.turbulence}
          {hovered.restructuring > 0 ? ` · ${hovered.restructuring} Restruct.` : ''}
          {hovered.departures > 0 ? ` · ${hovered.departures} Exit${hovered.departures > 1 ? 's' : ''}` : ''}
          {hovered.transitions > 0 ? ` · ${hovered.transitions} Appt.` : ''}
          {showNoise && hovered.routine > 0 ? ` · ${hovered.routine} Filtered` : ''}
        </div>
      )}

      <svg
        viewBox={`0 0 ${width} ${height}`}
        width="100%"
        height={height}
        style={{ display: 'block', overflow: 'visible' }}
        aria-label="36-month corporate turbulence seismograph"
      >
        {/* Subtle horizontal 50% gridline */}
        <line
          x1={padLeft}
          y1={getY(50)}
          x2={width - padRight}
          y2={getY(50)}
          stroke="#e4ded2"
          strokeDasharray="2 3"
          strokeWidth={1}
        />

        {/* Baseline */}
        <line
          x1={padLeft}
          y1={baselineY}
          x2={width - padRight}
          y2={baselineY}
          stroke="#bfb6a4"
          strokeWidth={1}
        />

        {/* Year tick marks */}
        {yearTicks.map(({ month, idx }) => {
          const x = getX(idx);
          return (
            <g key={month}>
              <line
                x1={x}
                y1={padTop}
                x2={x}
                y2={baselineY + 3}
                stroke="#e4ded2"
                strokeWidth={1}
              />
              <text
                x={x + 2}
                y={height - 3}
                fontSize="9"
                fontFamily="IBM Plex Mono, monospace"
                fill="#847e73"
              >
                {month.slice(0, 4)}
              </text>
            </g>
          );
        })}

        {/* Soft area wash */}
        <path d={areaPath} fill="rgba(191, 54, 38, 0.08)" />

        {/* Continuous seismograph trace */}
        <polyline
          fill="none"
          stroke="#171614"
          strokeWidth={1.35}
          strokeLinejoin="miter"
          points={linePoints}
        />

        {/* Individual monthly signal spikes */}
        {data.map((pt, i) => {
          const x = getX(i);
          const y = getY(pt.turbulence);
          const isRestruct = pt.restructuring > 0;
          const isDep = pt.departures > 0;
          const isTrans = pt.transitions > 0;
          const color = isRestruct
            ? '#bf3626'
            : isDep
            ? '#b5650d'
            : isTrans
            ? '#1f6552'
            : '#847e73';

          return (
            <g key={pt.month}>
              {pt.turbulence > 0 && (
                <>
                  <line
                    x1={x}
                    y1={baselineY}
                    x2={x}
                    y2={y}
                    stroke={color}
                    strokeWidth={hoveredIdx === i ? 3.2 : 2.1}
                  />
                  <circle
                    cx={x}
                    cy={y}
                    r={hoveredIdx === i ? 3.8 : 2.3}
                    fill={color}
                  />
                </>
              )}

              {/* Skeptic-filtered routine noise ticks underneath baseline when toggled on */}
              {showNoise && pt.routine > 0 && (
                <line
                  x1={x}
                  y1={baselineY + 1}
                  x2={x}
                  y2={baselineY + 6}
                  stroke="#9e978b"
                  strokeWidth={1.8}
                />
              )}

              {/* Invisible hover column */}
              {interactive && (
                <rect
                  x={x - step / 2}
                  y={0}
                  width={Math.max(step, 8)}
                  height={height}
                  fill="transparent"
                  onMouseEnter={() => setHoveredIdx(i)}
                  onClick={(e) => {
                    if (onSelectMonth && pt.event_ids.length > 0) {
                      e.stopPropagation();
                      onSelectMonth(pt.month);
                    }
                  }}
                />
              )}
            </g>
          );
        })}

        {/* Hover hairline */}
        {hoveredIdx !== null && (
          <line
            x1={getX(hoveredIdx)}
            y1={padTop}
            x2={getX(hoveredIdx)}
            y2={baselineY}
            stroke="#171614"
            strokeWidth={0.8}
            strokeDasharray="2 2"
            pointerEvents="none"
          />
        )}
      </svg>
    </div>
  );
};
