public class IncomeCtr {
    private final IncomeService service;

    public IncomeCtr(IncomeService service) {
        this.service = service;
    }

    @RequestMapping("/income.do")
    public void check(AppRequest request) {
        service.check(request.get("householdId"), request.get("decisionDate"));
    }
}
