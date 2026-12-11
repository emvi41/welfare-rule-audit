public class IncomeService {
    private final CommonDao dao;

    public IncomeService(CommonDao dao) {
        this.dao = dao;
    }

    public void check(String householdId, String decisionDate) {
        IncomeRow row = dao.selectOne("Income.findInputs", householdId, decisionDate);
        int householdSize = row.householdSize();
        long recognizedIncome = row.recognizedIncome();
        long limit = row.limitWon();
        boolean eligible = recognizedIncome < limit;
        dao.update("Income.storeRequirement", householdId, decisionDate, eligible);
    }
}
