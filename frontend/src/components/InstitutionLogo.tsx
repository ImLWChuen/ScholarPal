import React, { useEffect, useState } from "react";
import {
  getInstitutionInitials,
  resolveInstitutionLogoUrls,
} from "../utils/institutionLogo";

interface InstitutionLogoProps {
  institution: string;
  size?: number;
}

export const InstitutionLogo: React.FC<InstitutionLogoProps> = ({
  institution,
  size = 46,
}) => {
  const trimmed = institution.trim();
  const [urls, setUrls] = useState<string[]>([]);
  const [urlIndex, setUrlIndex] = useState(0);

  useEffect(() => {
    let active = true;
    setUrlIndex(0);

    if (!trimmed) {
      setUrls([]);
      return;
    }

    void resolveInstitutionLogoUrls(trimmed).then((found) => {
      if (active) {
        setUrls(found);
        setUrlIndex(0);
      }
    });

    return () => {
      active = false;
    };
  }, [trimmed]);

  const activeSrc = urls[urlIndex];
  const initials = getInstitutionInitials(trimmed);

  return (
    <div
      className="lg-inst-logo-frame"
      style={{ width: size, height: size }}
      aria-hidden="true"
    >
      {activeSrc ? (
        <img
          src={activeSrc}
          alt=""
          className="lg-inst-logo-img"
          onError={() => setUrlIndex((prev) => prev + 1)}
        />
      ) : (
        <span className="lg-inst-logo-fallback">{initials}</span>
      )}
    </div>
  );
};
