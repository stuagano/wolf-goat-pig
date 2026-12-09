import React from 'react';
import { ChampionMark } from './championMark';

export default function ChampionAvatar({ name, src, uploading, isOwnProfile, championships, onClick }) {
  return (
    <div
      className={`wgp-clubhouse__avatar-frame${isOwnProfile ? ' wgp-clubhouse__avatar-frame--clickable' : ''}`}
      onClick={onClick}
      title={isOwnProfile ? 'Change photo' : undefined}
    >
      {src ? (
        <img
          className="wgp-clubhouse__avatar"
          src={src}
          alt={name}
          style={{ opacity: uploading ? 0.5 : 1 }}
        />
      ) : (
        <div className="wgp-clubhouse__avatar-fallback" style={{ opacity: uploading ? 0.5 : 1 }}>
          🏌️
        </div>
      )}
      <ChampionMark seasons={championships} />
      {isOwnProfile && <div className="wgp-clubhouse__camera-badge">📷</div>}
    </div>
  );
}
