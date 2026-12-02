import React from "react";

export const ScholarPalCampusPhoto: React.FC = () => {
  return (
    <div className="signin-photo-frame">
      <img
        src="/images/campus-library-students.jpg"
        alt="University students studying together in a naturally lit campus library"
        className="signin-photo-img"
      />
      <div className="signin-photo-gradient" aria-hidden="true" />
      <div className="signin-photo-brand">
        <div className="signin-wordmark">ScholarPal</div>
        <p className="signin-tagline">Find and track scholarships</p>
      </div>
    </div>
  );
};
