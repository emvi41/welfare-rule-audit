function onCreate(app) {
    var req = new cpr.data.DataMap("incomeRequest");
    app.register(req);
    var res = new cpr.data.DataMap("incomeResponse");
    app.register(res);
    var sub = new cpr.protocols.Submission("checkIncome");
    sub.action = "/income.do";
    sub.mediaType = "application/json";
    sub.addRequestData(req);
    sub.addResponseData(res);
    app.register(sub);
}
