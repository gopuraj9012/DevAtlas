using System;
using System.Collections;

namespace Trading.Server
{
    public class OrderBook : MarshalByRefObject
    {
        private int _next = 1;

        public int Place(string symbol, int quantity)
        {
            return _next++;
        }

        public void Cancel(int orderId)
        {
        }

        public Hashtable Snapshot()
        {
            return new Hashtable();
        }
    }
}
