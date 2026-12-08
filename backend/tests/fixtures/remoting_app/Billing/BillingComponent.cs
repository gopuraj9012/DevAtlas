using System;
using System.EnterpriseServices;
using System.Runtime.InteropServices;

namespace Trading.Billing
{
    [ComVisible(true)]
    [Guid("6C1E1D2A-1B7E-4D7A-9C3E-2F1D8A7B6C5D")]
    [Transaction(TransactionOption.Required)]
    [ObjectPooling(MinPoolSize = 2, MaxPoolSize = 10)]
    [JustInTimeActivation]
    [SecurityRole("Billing")]
    public class BillingComponent : ServicedComponent
    {
        [AutoComplete]
        public void Charge(int customerId, decimal amount)
        {
            if (amount <= 0)
                throw new ArgumentOutOfRangeException(nameof(amount));
        }

        public decimal Balance(int customerId)
        {
            ContextUtil.SetComplete();
            return 0m;
        }
    }
}
