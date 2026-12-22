// Shared by the live snapshot and closed-project inspection.
async function readRules() {
    const drc = eda.pcb_Drc;
    for (const name of ["getCurrentRuleConfiguration", "getNetRules", "getRegionRules", "getNetByNetRules"]) {
        if (typeof drc?.[name] !== "function") throw Error("UNSUPPORTED_METHOD: pcb_Drc." + name);
    }
    const configuration = await drc.getCurrentRuleConfiguration();
    const net = await drc.getNetRules();
    const region = await drc.getRegionRules();
    const net_by_net = await drc.getNetByNetRules();
    const object = x => x !== null && typeof x === "object" && !Array.isArray(x);
    if (!object(configuration?.config) || typeof configuration.name !== "string" ||
        !Array.isArray(net) || !Array.isArray(region) || !object(net_by_net)) {
        throw Error("INVALID_RESPONSE: incomplete PCB rule configuration");
    }
    return {configuration, net, region, net_by_net};
}
