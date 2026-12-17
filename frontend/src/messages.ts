// Messages as the server forwards them from SCOUT sensors. They come from the
// radio or the network and may be crafted: every field is optional, and the
// types describe what a well-behaved sensor sends, not a guarantee.

/** Status heartbeat of a sensor (`/heartbeat`). */
export interface Heartbeat {
  sn?: string;
  /** [latitude, longitude] */
  gnss_position?: [number, number] | null;
  gnss_satellites?: number;
  receivers?: number;
  /** Unix time in seconds */
  timestamp?: number;
}

/** A Remote ID detection (`/odid`). */
export interface Detection {
  sn?: string;
  rssi?: number;
  /** Receiving technology; AVIATION_TECHS mark aircraft instead of drones */
  tech?: string;
  registration?: Registration | null;
  odid?: {
    BasicID?: BasicID[] | null;
    Location?: Location | null;
    SelfID?: { Desc?: string } | null;
    System?: System | null;
  };
}

export interface BasicID {
  UASID?: string;
  /** ASTM F3411 UA type, see UA_TYPES */
  UAType?: number;
}

export interface Location {
  Latitude?: number;
  Longitude?: number;
  /** WGS-84 height in metres */
  AltitudeGeo?: number | null;
  /** Naive ISO string in UTC */
  Timestamp?: string;
}

export interface System {
  OperatorLatitude?: number;
  OperatorLongitude?: number;
}

export interface Registration {
  maker?: string;
  model?: string;
  /** false when maker and model are only a best guess */
  certain?: boolean;
}

/** One stored message of the `/state` snapshot. */
export interface StateEntry<T> {
  message: T;
  /** Unix time in seconds */
  received_at: number;
}

/** The `/state` snapshot: the last minutes, one entry per sensor and UASID. */
export interface State {
  heartbeat: StateEntry<Heartbeat>[];
  odid: StateEntry<Detection>[];
}
