type LogoProps = {
  className?: string;
};

export function NovaShopLogoIcon({ className = "w-9 h-9" }: LogoProps) {
  return (
    <svg
      viewBox="0 0 100 100"
      fill="none"
      xmlns="http://www.w3.org/2000/svg"
      className={className}
      aria-hidden="true"
    >
      <path
        d="M35 30V22C35 12.5 65 12.5 65 22V30"
        stroke="#2563EB"
        strokeWidth="7.5"
        strokeLinecap="round"
      />
      <path
        d="M21 31C21 26.5 24.5 23 29 23H71C75.5 23 79 26.5 79 31L83 74C83.5 80.5 78.5 85 72 85H28C21.5 85 16.5 80.5 17 74L21 31Z"
        fill="#14243D"
      />
      <path
        d="M32 71L37.5 38H47.5L56 57.5L59.5 38H68L62.5 71H52.5L44 51.5L40.5 71H32Z"
        fill="#FFFFFF"
      />
      <path
        d="M52 61C52 54.4 57.4 49 64 49H79C85.6 49 91 54.4 91 61C91 67.6 85.6 73 79 73H66L55 82L57.5 71.8C54.2 69.8 52 65.7 52 61Z"
        fill="#2563EB"
      />
      <circle cx="63.5" cy="61" r="2.6" fill="#FFFFFF" />
      <circle cx="71.5" cy="61" r="2.6" fill="#FFFFFF" />
      <circle cx="79.5" cy="61" r="2.6" fill="#FFFFFF" />
    </svg>
  );
}

function SupportBotBadge({ className = "w-5 h-5" }: LogoProps) {
  return (
    <svg
      viewBox="0 0 28 28"
      fill="none"
      xmlns="http://www.w3.org/2000/svg"
      className={className}
      aria-hidden="true"
    >
      <circle cx="14" cy="4" r="2" fill="#14B8A6" />
      <path d="M14 6V9" stroke="#14B8A6" strokeWidth="2" strokeLinecap="round" />
      <rect x="2.5" y="13" width="2.5" height="6" rx="1.25" fill="#14B8A6" />
      <rect x="23" y="13" width="2.5" height="6" rx="1.25" fill="#14B8A6" />
      <path
        d="M5 13C5 10.2386 7.23858 8 10 8H18C20.7614 8 23 10.2386 23 13V18C23 20.7614 20.7614 23 18 23H11L6.5 26L7.5 22.4C6 21.5 5 19.9 5 18V13Z"
        fill="#14B8A6"
      />
      <rect x="8" y="11.5" width="12" height="8" rx="4" fill="#FFFFFF" />
      <circle cx="11.5" cy="15.5" r="1.4" fill="#14B8A6" />
      <circle cx="16.5" cy="15.5" r="1.4" fill="#14B8A6" />
    </svg>
  );
}

export function NovaShopLogoFull({ className = "" }: LogoProps) {
  return (
    <div className={`inline-flex items-center gap-3 select-none ${className}`}>
      <NovaShopLogoIcon className="w-11 h-11 shrink-0" />
      <div className="h-9 w-px bg-slate-300 shrink-0" />
      <div className="flex flex-col leading-none">
        <div className="text-[22px] font-bold tracking-tight">
          <span className="text-[#14243D]">Nova</span>
          <span className="text-[#2563EB]">Shop</span>
        </div>
        <div className="mt-1 flex items-center gap-1.5 text-[14px] font-semibold tracking-tight">
          <SupportBotBadge className="w-4 h-4 shrink-0" />
          <span>
            <span className="text-[#14243D]">Support</span>
            <span className="text-[#14B8A6]">AI</span>
          </span>
        </div>
      </div>
    </div>
  );
}

export function NovaShopLogoSidebar({ className = "" }: LogoProps) {
  return (
    <div className={`inline-flex items-center gap-2.5 select-none ${className}`}>
      <div className="w-9 h-9 rounded-xl bg-white/10 border border-white/15 flex items-center justify-center shrink-0 p-1">
        <NovaShopLogoIcon className="w-full h-full" />
      </div>
      <div className="flex flex-col leading-none">
        <div className="text-[17px] font-bold tracking-tight">
          <span className="text-white">Nova</span>
          <span className="text-[#60A5FA]">Shop</span>
        </div>
        <div className="mt-1 flex items-center gap-1 text-[11px] font-semibold tracking-tight">
          <SupportBotBadge className="w-3.5 h-3.5 shrink-0" />
          <span>
            <span className="text-slate-200">Support</span>
            <span className="text-[#14B8A6]">AI</span>
          </span>
        </div>
      </div>
    </div>
  );
}
